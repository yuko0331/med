"""生成建模用宽表：每条释放曲线一行。

用法：python3 -I src/lc_wide/build_wide.py [--total data/raw/extraction/lc_total_v1.json]
          [--norm data/raw/wide/norm_v1/merged_norm_adjudicated.json] [--db data/processed/lc_total_v1]
          [--out data/processed/lc_wide_v1] [--min-col 8]

步骤：
1. 单位换算：释放实验里非 % 的扒图点（µg、mg、µg/cm²），用两个模型核对过的投药量（和扩散面积）换算成累计释放 %，
   作为扒图点加回（conf=converted，容差 ±5 个百分点），再用 lc_flatten 重新判档。缺投药量的不换算。
2. 每条释放曲线一行：
   - 标识：study_id、batch、test、label、途径归类、剂型状态、年份
   - 目标：release_class、q24_est、q168_est、t50_h、24 h / 7 d 释放量上下界、正文点数、扒图点数
   - 组成（占整个制剂的 wt%）：常见组分各一列（至少 --min-col 行用到），全部组分按类别汇总，药物合计和药物名，
     组成状态（前体 / 凝胶 / 分散体…）、组成是否完整、两个模型是否一致
   - 释放条件：方法、介质、pH、温度、介质体积、截留分子量、搅拌、样品量、投药量、实验时长
   - 相态：水化后（过量水 / 释放介质中）和制备时的主要相态类别，以及全部相态原文
3. 输出：wide_release.csv、components_wt_long.csv（每个处方每个组分一行）、data_dictionary.csv、
   flat/（换算后重新拉平的全套表）。
"""
import argparse, collections, copy, csv, json, os, re, subprocess, sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from vocab import VOCAB, CLASSES  # noqa: E402

PHASE_GROUP = [("cubic_micellar", r"^fd3m$"), ("cubic", r"pn3m|ia3d|im3m|cubic|p4332|pm3n"), ("hexagonal", r"^h[12]$|hexagonal"),
               ("lamellar", r"lalpha|lbeta|^lc$|lamellar|lα"), ("sponge", r"sponge|^l3$"),
               ("isotropic", r"isotropic|^l[12]$|micellar|^me$|microemulsion")]


def phase_group(raw):
    r = str(raw or "").strip().lower()
    if not r:
        return None
    parts = [x.strip() for x in re.split(r"\+", r) if x.strip()]
    gs = []
    for x in parts:
        g = next((g for g, pat in PHASE_GROUP if re.search(pat, x)), "other")
        if g not in gs:
            gs.append(g)
    return gs[0] if len(gs) == 1 else "mixed:" + "+".join(gs)


CONTROL = re.compile(r"solution|free |^free|control|commercial|marketed|suspension|taxol|cream|ointment|injection$|reference", re.I)
HYDRATED = re.compile(r"excess|hydrat|after|equilibr|pbs|release medium|in water|day|h in|immers|solvent exchange|diluted|dilution", re.I)
AS_MADE = re.compile(r"precursor|as[- ]prepared|as formulated|before|fresh|neat|bulk", re.I)


def read_csv(p):
    return list(csv.DictReader(open(p, encoding="utf-8-sig")))


def write_csv(p, rows, keys=None):
    keys = keys or list(dict.fromkeys(k for r in rows for k in r))
    with open(p, "w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, keys, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)


def num(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def unit_kind(u):
    u = str(u or "").lower().replace("μ", "µ").replace("²", "2").replace(" ", "")
    if re.fullmatch(r"(µg|ug|mcg)", u):
        return "ug"
    if re.fullmatch(r"mg", u):
        return "mg"
    if re.fullmatch(r"(µg|ug|mcg)/cm2", u):
        return "ug_cm2"
    if re.fullmatch(r"mg/cm2", u):
        return "mg_cm2"
    return None


def convert_units(total, norm):
    """非 % 扒图点 → %；返回换算后的 JSON 副本和日志"""
    doses = {}
    for p in norm["papers"]:
        for d in p.get("doses", []):
            if d.get("conf") == "conflict" and not d.get("adjudicated"):
                continue
            doses[(p["study_id"], d.get("test"), d.get("label"))] = d
    out = copy.deepcopy(total)
    log = []
    for p in out["papers"]:
        sid = p["study_id"]
        by_label = collections.defaultdict(list)
        for (s, t, lab), d in doses.items():
            if s == sid:
                by_label[lab].append(d)
        for t in p.get("release", []):
            raw = t.get("points_fig_raw") or []
            if not raw:
                continue
            for q in raw:
                kind = unit_kind(q.get("unit"))
                lab = q.get("label")
                d = doses.get((sid, t.get("test"), lab))
                if d is None and len(by_label.get(lab, [])) == 1:
                    d = by_label[lab][0]
                v = num(q.get("value"))
                reason = None
                if kind is None:
                    reason = f"unit {q.get('unit')!r} is not an amount"
                elif d is None or num(d.get("dose_mg")) in (None, 0):
                    reason = "no dose"
                elif kind in ("ug_cm2", "mg_cm2") and not num(d.get("area_cm2")):
                    reason = "no area"
                elif v is None:
                    reason = "no value"
                if reason:
                    log.append({"study_id": sid, "test": t.get("test"), "label": lab, "t_h": q.get("t_h"), "unit": q.get("unit"),
                                "value": q.get("value"), "converted_pct": None, "reason": reason})
                    continue
                mg = {"ug": v / 1000, "mg": v, "ug_cm2": v * num(d.get("area_cm2")) / 1000,
                      "mg_cm2": v * num(d.get("area_cm2"))}[kind]
                pct = round(100 * mg / num(d["dose_mg"]), 3)
                t["points"].append({"label": lab, "t_h": q.get("t_h"), "op": "≈", "pct": pct, "conf": "converted",
                                    "digitized": True, "tol": 5.0,
                                    "src": f"converted from {q.get('value')} {q.get('unit')} with dose {d['dose_mg']} mg"
                                           + (f", area {d.get('area_cm2')} cm2" if kind.endswith("cm2") else "")})
                log.append({"study_id": sid, "test": t.get("test"), "label": lab, "t_h": q.get("t_h"), "unit": q.get("unit"),
                            "value": q.get("value"), "converted_pct": pct, "reason": None})
    return out, log


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--total", default="data/raw/extraction/lc_total_v1.json")
    ap.add_argument("--norm", default="data/raw/wide/norm_v1/merged_norm_adjudicated.json")
    ap.add_argument("--db", default="data/processed/lc_total_v1")
    ap.add_argument("--out", default="data/processed/lc_wide_v1")
    ap.add_argument("--min-col", type=int, default=8)
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    total = json.load(open(a.total, encoding="utf-8"))
    norm = json.load(open(a.norm, encoding="utf-8"))

    # 1. 单位换算 + 重新拉平
    conv, clog = convert_units(total, norm)
    conv_p = os.path.join(a.out, "lc_total_converted.json")
    json.dump(conv, open(conv_p, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    flat = os.path.join(a.out, "flat")
    r = subprocess.run([sys.executable, "-I", "src/lc_flatten.py", "--in", conv_p, "--out", flat], capture_output=True, text=True)
    if r.returncode:
        sys.exit(r.stderr)
    write_csv(os.path.join(a.out, "unit_conversion_log.csv"), clog,
              ["study_id", "test", "label", "t_h", "unit", "value", "converted_pct", "reason"])

    labels = read_csv(os.path.join(flat, "release_labels.csv"))
    tests = {(x["pmid"], x["test"]): x for x in read_csv(os.path.join(flat, "release_tests.csv"))}
    studies = {x["study_id"]: x for x in read_csv(os.path.join(a.db, "studies.csv"))}
    phases = collections.defaultdict(list)
    for x in read_csv(os.path.join(flat, "phase.csv")):
        phases[(x["pmid"], x["label"])].append(x)
    comp = {}
    doses = {}
    for p in norm["papers"]:
        for f in p["formulations"]:
            comp[(p["study_id"], f["label"])] = f
        for d in p.get("doses", []):
            doses[(p["study_id"], d.get("test"), d.get("label"))] = d

    def canon(n):
        n = str(n or "").strip()
        if n.lower().startswith("other:"):
            return "other:" + n.split(":", 1)[1].strip().lower()
        return {k.lower(): k for k in VOCAB}.get(n.lower(), n)

    def comp_vec(f):
        v = collections.defaultdict(float)
        cl = {}
        for c in f.get("components") or []:
            w = num(c.get("wt_pct"))
            if w is None:
                continue
            k = canon(c.get("canonical"))
            v[k] += w
            cl[k] = VOCAB[k][0] if k in VOCAB else (c.get("class") or "polymer")
        return v, cl

    # 常见组分出列
    freq = collections.Counter()
    for x in labels:
        f = comp.get((x["pmid"], x["label"]))
        if f and f.get("complete"):
            freq.update(k for k, w in comp_vec(f)[0].items() if w > 0)
    cols = [k for k, n in freq.most_common() if n >= a.min_col]

    rows = []
    for x in labels:
        sid, lab, test = x["pmid"], x["label"], x["test"]
        st = studies.get(sid, {})
        t = tests.get((sid, test), {})
        f = comp.get((sid, lab)) or {}
        v, cl = comp_vec(f) if f else ({}, {})
        drugs = f.get("drugs") or []
        dwt = [num(d.get("wt_pct")) for d in drugs]
        row = {
            "study_id": sid, "batch": st.get("batch"), "test": test, "label": lab,
            "route_group": st.get("route_group"), "dosage_state_study": st.get("dosage_state"), "year": st.get("year"),
            "release_class": x["release_class"], "q24_est": x["q24_est"], "q168_est": x["q168_est"], "t50_h": x["t50_h"],
            "q24_lb": x["q24_lb"], "q24_ub": x["q24_ub"], "q168_lb": x["q168_lb"], "q168_ub": x["q168_ub"],
            "n_text_pts": x["n_text_pts"], "n_fig_pts": x["n_fig_pts"],
            "comp_state": f.get("state"), "comp_complete": bool(f.get("complete")) if f else None,
            "comp_conf": f.get("conf"), "comp_sum": round(sum(v.values()) + sum(d for d in dwt if d is not None), 2) if f else None,
        }
        for k in cols:
            row[f"wt_{k}"] = round(v.get(k, 0.0), 3) if f.get("complete") else (round(v[k], 3) if k in v else None)
        for c in CLASSES:
            if c == "drug":
                continue
            s = sum(w for k, w in v.items() if cl.get(k) == c)
            row[f"wt_class_{c}"] = round(s, 3) if f.get("complete") else (round(s, 3) if s else None)
        row["wt_drug_total"] = round(sum(d for d in dwt if d is not None), 4) if any(d is not None for d in dwt) else (0.0 if f.get("complete") and not drugs else None)
        row["drug_names"] = "; ".join(str(d.get("name")) for d in drugs) or None
        row["n_components"] = len([k for k, w in v.items() if w > 0]) if f else None
        lip = sum(w for k, w in v.items() if cl.get(k) in ("lipid", "phospholipid", "surfactant"))   # Brij、吐温等也能成液晶
        row["control_guess"] = bool((f.get("complete") and lip == 0) or CONTROL.search(lab) or t.get("is_control") in ("True", True))
        row["other_components"] = "; ".join(f"{k}={round(w, 2)}" for k, w in v.items() if k not in cols and w > 0) or None
        # 释放条件
        d = doses.get((sid, test, lab))
        row.update({"apparatus": t.get("apparatus"), "medium": t.get("medium"), "medium_ph": t.get("medium_ph"),
                    "temp_c": t.get("temp_c"), "volume_ml": t.get("volume_ml"), "mwco_kda": t.get("mwco_kda"),
                    "agitation": t.get("agitation"), "sample": t.get("sample"), "duration_h": t.get("duration_h"),
                    "dose_mg": d.get("dose_mg") if d else None, "dose_conf": d.get("conf") if d else None})
        # 相态
        ph = phases.get((sid, lab), [])
        hyd = collections.Counter(phase_group(p["phase"]) for p in ph if HYDRATED.search(p["state"] or "") and phase_group(p["phase"]))
        made = collections.Counter(phase_group(p["phase"]) for p in ph if AS_MADE.search(p["state"] or "") and not HYDRATED.search(p["state"] or "") and phase_group(p["phase"]))
        row["phase_hydrated"] = hyd.most_common(1)[0][0] if hyd else None
        row["phase_as_made"] = made.most_common(1)[0][0] if made else None
        row["phases_all"] = "; ".join(dict.fromkeys(p["phase"] for p in ph if p["phase"])) or None
        rows.append(row)
    write_csv(os.path.join(a.out, "wide_release.csv"), rows)

    # 处方组分长表（所有换算过的处方）
    longrows = []
    for p in norm["papers"]:
        for f in p["formulations"]:
            for c in f.get("components") or []:
                k = canon(c.get("canonical"))
                longrows.append({"study_id": p["study_id"], "label": f["label"], "state": f.get("state"), "complete": f.get("complete"),
                                 "conf": f.get("conf"), "kind": "component", "raw": c.get("raw"), "canonical": k,
                                 "class": VOCAB[k][0] if k in VOCAB else c.get("class"), "wt_pct": c.get("wt_pct"), "how": c.get("how")})
            for dd in f.get("drugs") or []:
                longrows.append({"study_id": p["study_id"], "label": f["label"], "state": f.get("state"), "complete": f.get("complete"),
                                 "conf": f.get("conf"), "kind": "drug", "raw": dd.get("raw"), "canonical": dd.get("name"),
                                 "class": "drug", "wt_pct": dd.get("wt_pct"), "how": dd.get("how")})
    write_csv(os.path.join(a.out, "components_wt_long.csv"), longrows)

    # 数据字典
    desc = {
        "study_id": "文献 ID：PMC 批是 PMID，交接包批是交接包研究 ID", "batch": "pmc / handoff_pdf", "test": "释放实验名",
        "label": "处方标签（原文叫法）", "route_group": "给药途径归类（studies.csv）", "dosage_state_study": "文献层面的剂型状态",
        "year": "发表年份", "release_class": "A：24 h 内释放 ≥ 80%；B：一周内；C：一周以上；待定：数据不够",
        "q24_est": "24 h 累计释放 % 插值估计", "q168_est": "7 d 累计释放 % 插值估计", "t50_h": "释放 50% 的时间（h），插值",
        "q24_lb": "24 h 释放量下界", "q24_ub": "24 h 释放量上界", "q168_lb": "7 d 释放量下界", "q168_ub": "7 d 释放量上界",
        "n_text_pts": "参与判档的正文数值点数", "n_fig_pts": "参与判档的扒图点数（含单位换算点）",
        "comp_state": "组成对应的状态：precursor 前体 / gel 凝胶 / dispersion 分散体 / solution / suspension / solid / other",
        "comp_complete": "组成是否完整（合计 100 ± 0.5）", "comp_conf": "两个模型换算是否一致：both / both_class / single:x / incomplete / adjudicated",
        "comp_sum": "组分 + 药物合计 wt%", "wt_drug_total": "药物合计 wt%", "drug_names": "药物名",
        "n_components": "组分数（不含药物）", "other_components": "没单独出列的组分及其 wt%",
        "control_guess": "可能是对照组：组成里没有脂质、磷脂和表面活性剂，或名字像对照（溶液、游离药物、市售品等），建模时一般排除",
        "apparatus": "释放方法：membraneless 直接浸没 / dialysis_bag 透析袋 / franz_cell / USP_basket / USP_paddle / other",
        "medium": "释放介质", "medium_ph": "介质 pH", "temp_c": "温度 °C", "volume_ml": "介质体积 mL", "mwco_kda": "透析膜截留分子量 kDa",
        "agitation": "搅拌方式（原文）", "sample": "样品量（原文）", "duration_h": "实验时长 h", "dose_mg": "每个释放容器里的药量 mg",
        "dose_conf": "投药量两个模型是否一致", "phase_hydrated": "水化后（过量水 / 介质中）的主要相态类别",
        "phase_as_made": "制备时（前体 / 刚制备）的主要相态类别", "phases_all": "该处方记录到的全部相态（原文名）",
    }
    dic = []
    for k in rows[0].keys() if rows else []:
        if k.startswith("wt_class_"):
            c = k[len("wt_class_"):]
            dic.append({"column": k, "description": f"类别合计 wt%：{CLASSES.get(c, c)}"})
        elif k.startswith("wt_") and k != "wt_drug_total":
            c = k[3:]
            info = VOCAB.get(c)
            dic.append({"column": k, "description": f"组分 wt%（占整个制剂）：{c}" + (f"（{info[0]}）" if info else "")})
        else:
            dic.append({"column": k, "description": desc.get(k, "")})
    write_csv(os.path.join(a.out, "data_dictionary.csv"), dic, ["column", "description"])

    cls = collections.Counter(r["release_class"] for r in rows)
    comp_ok = sum(1 for r in rows if r["comp_complete"])
    conv_ok = sum(1 for x in clog if x["converted_pct"] is not None)
    print(f"rows {len(rows)} | classes {dict(cls)}")
    print(f"composition complete {comp_ok}/{len(rows)} | conf {dict(collections.Counter(r['comp_conf'] for r in rows))}")
    print(f"component columns ({len(cols)}): {cols}")
    print(f"unit conversion: {conv_ok} points converted, {len(clog) - conv_ok} not ({dict(collections.Counter(x['reason'] for x in clog if x['reason']))})")
    print("out:", a.out)


if __name__ == "__main__":
    main()
