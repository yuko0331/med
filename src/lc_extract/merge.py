"""把两个模型的提取合并成一份共识数据，每条记录标注置信度。

用法：python3 -I src/lc_extract/merge.py <codex_dir> <agy_dir> <out_json> [--ids ids.txt]
置信度：
  both      两个模型一致
  conflict  两边都有但数值/相态不同：两份都保留，待人工或 Claude 对原文裁定
  single:X  只有一个模型提到：保留，待核
输出结构沿用 lc_extract_v0（papers 列表），可直接喂 src/lc_flatten.py；
每条记录多一个 "conf" 字段，处方另有 "comp_alt"（冲突时另一模型的组成）。
"""
import argparse, json, os, re, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from compare import (index, label_map, ltoks, nlabel, ncomp, nphase, nmetric, nyesno, same, same_comp, t_hours,  # noqa: E402
                     num, phase_compatible, qual_tokens)
from aliases import manual_for  # noqa: E402


def load(d, pmid):
    p = os.path.join(d, f"{pmid}.json")
    return json.load(open(p, encoding="utf-8")) if os.path.exists(p) else None


def merge_paper(a, b, na="codex", nb="agy", pid=None):
    if a is None or b is None:
        x = a or b
        tag = na if a else nb
        out = convert(x, f"single:{tag}")
        out["merge_note"] = f"only {tag} produced output"
        return out
    A, B = index(a), index(b)
    lm = label_map(A, B, manual_for(pid))     # A 标签 → B 标签（含人工核过的别名）
    inv = {v: k for k, v in lm.items()}
    out = convert(a, None)
    out["merge_note"] = "codex as base; agy compared item by item"
    # 处方
    fb = {nlabel(f["label"]): f for f in b.get("formulations", [])}
    forms = []
    for f in out["formulations"]:
        la = nlabel(f["label"])
        if la in lm:
            g = fb[lm[la]]
            if lm[la] != la:                    # 两个模型叫法不同：记下另一模型的名字
                f["label_" + nb] = g["label"]
            ca = {ncomp(k): v for k, v in f["comp"].items()}
            cb = {ncomp(k): v for k, v in (g.get("comp") or {}).items()}
            sc = same_comp(ca, cb)
            if sc == "both":
                f["conf"] = "both"
            elif sc == "naming":            # 数值一致、组分叫法不同：算一致，另一模型的叫法留作别名
                f["conf"], f["comp_alias"] = "both", g.get("comp")
            else:
                f.update(resolve_comp(f.get("comp") or {}, g.get("comp") or {}))
        else:
            f["conf"] = f"single:{na}"
        forms.append(f)
    for lb, g in fb.items():
        if lb not in inv:
            h = dict(g)
            h["conf"] = f"single:{nb}"
            forms.append(h)
    out["formulations"] = forms

    def lab_b2a(lbl):
        return inv.get(nlabel(lbl), nlabel(lbl))

    # 相态
    pb = {}
    for x in b.get("phase", []):
        wd = x.get("with_drug")
        pb.setdefault((lab_b2a(x["label"]), wd), []).append(x)
    used = set()
    ph = []
    for x in out["phase"]:
        k = (nlabel(x["label"]), x.get("with_drug"))
        if k in pb:
            used.add(k)
            ok = phase_compatible({nphase(x.get("phase") or "")}, {nphase(y.get("phase") or "") for y in pb[k]})
            if ok:
                x["conf"] = "both"
            elif not x.get("phase") and any(y.get("phase") for y in pb[k]):
                x["phase"] = next(y.get("phase") for y in pb[k] if y.get("phase"))
                x["conf"] = "adjudicated:agy"
                x["adjudication"] = "codex left phase blank (e.g. hexagonal of unspecified topology); agy value taken"
            else:
                x["conf"] = "conflict"
                x["phase_alt"] = [y.get("phase") for y in pb[k]]
        else:
            x["conf"] = f"single:{na}"
        ph.append(x)
    for k, ys in pb.items():
        if k not in used:
            for y in ys:
                ph.append({**convert_phase(y), "conf": f"single:{nb}"})
    out["phase"] = ph

    # 释放点：按 (标签, 小时) 对齐；B 端同键可能有多条（不同实验/介质），任一匹配即算一致
    rb, src_test = {}, {}
    for ti, t_ in enumerate(b.get("release", [])):
        for p in t_.get("points", []):
            try:
                k = (lab_b2a(p["label"]), round(t_hours(p), 2))
            except Exception:
                continue
            rb.setdefault(k, []).append(p)
            src_test[id(p)] = ti
    seen = set()
    for t_ in out["release"]:
        for p in t_["points"]:
            k = (nlabel(p["label"]), round(p["t_h"], 2))
            if k in rb:
                seen.add(k)
                ok = any(q.get("op") == p.get("op") and same(q.get("pct"), p.get("pct")) for q in rb[k])
                p["conf"] = "both" if ok else "conflict"
                if not ok:
                    p["alt"] = {"op": rb[k][0].get("op"), "pct": rb[k][0].get("pct")}
            else:
                p["conf"] = f"single:{na}"
    # 只有 B 有的点：标签换成 A 的叫法（处方已配上的），逐点放进对应的 A 实验（以前一律塞进 A 的第一个实验，
    # 会把不同介质 / 药物的点混在一起）。agy 的实验名常只是编号（R1、R2），不能靠名字对，依次看：
    # 声明了该处方的 A 实验 → 多个时比共有数据点、图号、处方集合重合度 → 都没有时按图号 / 处方集合整体对 → 新建实验
    a_raw = {nlabel(f["label"]): f["label"] for f in a.get("formulations", [])}

    def to_a(lbl):
        k = nlabel(lbl)
        return a_raw.get(inv[k], lbl) if k in inv else lbl

    def fig_nums(x):
        return set(re.findall(r"(?i)fig(?:ure)?s?\.?\s*(S?\d+)", str(x or "")))

    tests_b = b.get("release", [])
    A_t = list(out["release"])              # 只在 A 原有的实验里挑；新建的 agy 实验另记
    a_labs = [{nlabel(x) for x in (ta.get("labels") or [])} | {nlabel(p["label"]) for p in ta["points"]} for ta in A_t]
    a_keys = [{(nlabel(p["label"]), round(p["t_h"], 2)) for p in ta["points"]} for ta in A_t]

    def b_info(ti):
        tb = tests_b[ti]
        labs = {lab_b2a(x) for x in (tb.get("labels") or [])} | {lab_b2a(q["label"]) for q in tb.get("points", []) if q.get("label")}
        keys = {(lab_b2a(q["label"]), round(t_hours(q), 2)) for q in tb.get("points", []) if q.get("label") and _th_ok(q)}
        return labs, keys, fig_nums(tb.get("figure"))

    def score(i, info):
        labs, keys, figs = info
        return (len(a_keys[i] & keys), bool(figs and figs & fig_nums(A_t[i].get("figure"))),
                len(a_labs[i] & labs) / max(1, len(a_labs[i] | labs)))

    def best(cands, info):
        if len(cands) == 1:
            return cands[0]
        sc = {i: score(i, info) for i in cands}
        top = max(sc.values())
        win = [i for i in cands if sc[i] == top]
        return win[0] if len(win) == 1 and top != (0, False, 0) else None

    info_cache, new_tests = {}, {}
    for k, qs in rb.items():
        if k in seen:
            continue
        for q in qs:
            ti = src_test[id(q)]
            if ti not in info_cache:
                info_cache[ti] = b_info(ti)
            info = info_cache[ti]
            L = lab_b2a(q["label"])
            cands = [i for i in range(len(A_t)) if L in a_labs[i]]
            i = best(cands, info) if cands else best(list(range(len(A_t))), info) if A_t else None
            if i is not None:
                ta = A_t[i]
            else:
                if ti not in new_tests:
                    bt = tests_b[ti]
                    name = " ".join(x for x in (str(bt.get("test") or ""), "[agy]", str(bt.get("figure") or "")) if x).strip()
                    new_tests[ti] = {**{kk: vv for kk, vv in bt.items() if kk != "points"}, "test": name, "test_" + nb: bt.get("test"),
                                     "duration_h": None, "points": [], "labels": [], "conf": f"single:{nb}"}
                    out["release"].append(new_tests[ti])
                ta = new_tests[ti]
            pt = {**convert_point(q), "conf": f"single:{nb}"}
            lab = to_a(q["label"])
            # A 的释放标签有时比处方名多个后缀（"7.85:0.065 + siRNA"、"(E/L)Go50 Tα1"）：实验里唯一一个以它开头的标签就用那个
            own = {nlabel(p_["label"]): p_["label"] for p_ in ta["points"]} | {nlabel(x): x for x in (ta.get("labels") or [])}
            if nlabel(lab) not in own:
                pre = [v for kk, v in own.items() if kk.startswith(nlabel(lab)) and kk != nlabel(lab)]
                if len(pre) == 1:
                    lab = pre[0]
            if lab != q["label"]:
                pt["label_" + nb], pt["label"] = q["label"], lab
            ta["points"].append(pt)
            ta.setdefault("labels", [])
            if pt["label"] not in ta["labels"]:
                ta["labels"].append(pt["label"])

    # 体内指标
    ib = {}
    for g in b.get("invivo", []):
        for m in g.get("metrics", []):
            ib.setdefault((lab_b2a(g["label"]), nmetric(m["name"])), []).append(m)
    for g in out["invivo"]:
        for m in g["metrics"]:
            k = (nlabel(g["label"]), nmetric(m["name"]))
            if k in ib:
                ok = any(same(m.get("value"), q.get("value")) for q in ib[k])
                m["conf"] = "both" if ok else "conflict"
                if not ok:
                    m["alt"] = [q.get("value") for q in ib[k]]
            else:
                m["conf"] = f"single:{na}"
    # 流变
    rbh = {}
    for r in b.get("rheology", []):
        rbh.setdefault((lab_b2a(r["label"]), str(r.get("test")), str(r.get("sample"))), []).append(r)
    for r in out["rheology"]:
        k = (nlabel(r["label"]), str(r.get("test")), str(r.get("sample")))
        if k in rbh:
            vals = [q.get("value") for q in rbh[k]]
            ok = any(same(r.get("value"), v2) or nyesno(r.get("value")) == nyesno(v2)
                     or bool(qual_tokens(r.get("value")) & qual_tokens(v2)) for v2 in vals)
            r["conf"] = "both" if ok else "conflict"
            if not ok:
                r["alt"] = vals
        else:
            r["conf"] = f"single:{na}"
    out["digitize"] = sorted(set(out.get("digitize", [])) | set(b.get("digitize", [])))
    out["flags"] = list(dict.fromkeys(out.get("flags", []) + [f"[agy] {x}" for x in b.get("flags", [])]))
    out["relevance_alt"] = b.get("relevance")
    return out


def resolve_comp(ra, rb):
    """两边组成不同但不矛盾时的裁定规则（只用数字，不看原文）：
    - 共享组分数值一致、合并后总和不超过约 100（或一边为空）→ 取并集，conf=union
    - 共享组分数值一致、但两边各自已是完整的 100% → 基准不同（如一边比例一边 wt%），conf=complementary，两份都留
    - 共享组分数值不同 → conflict，两份都留，待对原文裁定"""
    na_ = {ncomp(k): (k, v) for k, v in ra.items()}
    nb_ = {ncomp(k): (k, v) for k, v in rb.items()}
    shared = set(na_) & set(nb_)
    if any(not same(na_[k][1], nb_[k][1]) for k in shared):
        return {"conf": "conflict", "comp_alt": rb}
    union = dict(ra)
    for k, (orig, v) in nb_.items():
        if k not in na_:
            union[orig] = v
    sa = sum(v for v in (num(x) for x in ra.values()) if v is not None)
    sb = sum(v for v in (num(x) for x in rb.values()) if v is not None)
    su = sum(v for v in (num(x) for x in union.values()) if v is not None)
    if not ra or not rb or su <= 102:
        return {"comp": union, "conf": "union", "comp_sources": {"codex": ra, "agy": rb}}
    if 98 <= sa <= 102 or 98 <= sb <= 102:
        return {"conf": "complementary", "comp_alt": rb}
    return {"comp": union, "conf": "union", "comp_sources": {"codex": ra, "agy": rb}}


def _th_ok(p):
    try:
        t_hours(p)
        return True
    except Exception:
        return False


def convert_point(p):
    q = dict(p)
    q["t_h"] = round(t_hours(p), 4)
    return q


def convert_phase(x):
    y = dict(x)
    if y.get("spacing_unit") in ("nm", None) and y.get("spacing_value") is not None:
        y["spacing_nm"] = y["spacing_value"]
    elif y.get("spacing_unit") in ("Å", "A", "angstrom") and y.get("spacing_value") is not None:
        y["spacing_nm"] = round(float(y["spacing_value"]) / 10, 4)
    y["spacing_type"] = {"d_spacing": "d_bragg", "lattice_parameter": "lattice_a"}.get(y.get("spacing_type"), y.get("spacing_type"))
    return y


def convert(d, conf):
    """v1 → v0 兼容结构（lc_flatten 能读）。"""
    drugs = d.get("drugs") or []
    out = {
        "pmid": d.get("pmid"), "pmcid": d.get("pmcid"), "doi": d.get("doi"), "year": d.get("year"),
        "journal": d.get("journal"), "system": d.get("system"),
        "dosage_state": (d.get("relevance") or {}).get("dosage_state"),
        "relevance": d.get("relevance"),
        "route": d.get("route"),
        "drug": {"name": "; ".join(x.get("name") or "" for x in drugs),
                 "loading_raw": "; ".join(x.get("loading_raw") or "" for x in drugs if x.get("loading_raw")),
                 "salt_form": "; ".join(x.get("salt_form") or "" for x in drugs if x.get("salt_form"))} if drugs else None,
        "comp_unit": d.get("comp_unit"),
        "formulations": [dict(f, comp=f.get("comp") or {}) for f in d.get("formulations", [])],
        "phase": [convert_phase(x) for x in d.get("phase", [])],
        "phase_diagrams": d.get("phase_diagrams", []),
        "rheology": [dict(r) for r in d.get("rheology", [])],
        "release": [],
        "permeation": d.get("permeation", []),
        "invivo": [dict(g, metrics=[dict(m) for m in g.get("metrics", [])]) for g in d.get("invivo", [])],
        "digitize": d.get("digitize", []),
        "flags": d.get("flags", []),
        "extracted_by": d.get("_extracted_by"),
    }
    for t in d.get("release", []):
        tt = {k: v for k, v in t.items() if k != "points"}
        tt["duration_h"] = None
        pts = []
        for p in t.get("points", []):
            try:
                pts.append(convert_point(p))
            except Exception:
                pass
        tt["points"] = pts
        out["release"].append(tt)
    if conf:
        for blk in ("formulations", "phase", "rheology"):
            for x in out[blk]:
                x["conf"] = conf
        for t in out["release"]:
            for p in t["points"]:
                p["conf"] = conf
        for g in out["invivo"]:
            for m in g["metrics"]:
                m["conf"] = conf
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("codex_dir")
    ap.add_argument("agy_dir")
    ap.add_argument("out_json")
    ap.add_argument("--ids")
    ap.add_argument("--file-key", action="store_true",
                    help="用文件名（如交接包研究 ID）作 pmid 键；模型读到的 PMID 存进 pmid_reported")
    a = ap.parse_args()
    ids = ([l.strip() for l in open(a.ids) if l.strip()] if a.ids else
           sorted({f[:-5] for d in (a.codex_dir, a.agy_dir) for f in os.listdir(d) if f.endswith(".json")
                   and (f[:-5].isdigit() or a.file_key)}))
    papers = []
    for pmid in ids:
        ca, gb = load(a.codex_dir, pmid), load(a.agy_dir, pmid)
        if ca is None and gb is None:
            continue
        mp = merge_paper(ca, gb, pid=pmid)
        if a.file_key:
            mp["pmid_reported"] = mp.get("pmid")
            mp["pmid"] = pmid
            mp["study_id"] = pmid
        papers.append(mp)
    json.dump({"schema": "lc_extract_v1_merged", "sources": ["gpt-6.2-astra@codex", "gemini-4-carbon-high@agy"],
               "extraction_mode": "ai_only", "papers": papers},
              open(a.out_json, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(f"merged {len(papers)} papers -> {a.out_json}")


if __name__ == "__main__":
    main()
