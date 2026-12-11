"""把扒图结果并回提取数据：释放点挂到对应的释放实验，相图点单独出表，并和正文数值对比估算扒图误差。

用法：python3 -I src/lc_extract/fig_integrate.py <adjudicated.json> <fig_merged.json> <out.json> <out_csv_dir>
释放：
  - 释放实验的 "figure" 字段（如 "Fig 4A"）→ 对应图和面板；曲线按处方标签 / 图例对上实验里的处方
  - 只并 y 轴是 % 的点：op "≈"，两模型一致的点容差 2.5 个百分点，单模型的点 4 个百分点（tol 字段）
  - 同一处方同一时间正文已有数值时，扒图点标 dup_of_text，不参与判档，只用来估算扒图误差
  - y 轴不是 %（mg、µg/cm² 等）的点另存 points_fig_raw，等换算
相图：marks（图上的实测点）和 grid（相区网格采样）写成 CSV。
"""
import csv, json, os, re, sys, collections

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from fig_worklist import refs, panel_letters  # noqa: E402
import difflib  # noqa: E402

TOL = {"both": 2.5, "adjudicated": 3.0, "single": 4.0}


def norm(s):
    s = str(s or "").lower().replace("α", "a").replace("β", "b").replace("–", "-")
    return re.sub(r"[^a-z0-9%+.]", "", s)


# 人工映射：(task_id, 面板, 图例) -> (实验名 或 None, 处方标签, 理由)。Claude 对照图注和处方组成写死
MANUAL_SERIES = {
    ("42293391_fig3", "A (upper left, 7% CO)", "PC:GMO=40:60"): (None, "Rop@F1", "7% CO + PC:GMO 40:60 = F1（处方表）"),
    ("42293391_fig3", "A (upper left, 7% CO)", "PC:GMO=50:50"): (None, "Rop@F2", "7% CO + 50:50 = F2"),
    ("42293391_fig3", "A (upper left, 7% CO)", "PC:GMO=60:40"): (None, "Rop@F3", "7% CO + 60:40 = F3"),
    ("42293391_fig3", "A (upper right, 14% CO)", "PC:GMO=40:60"): (None, "Rop@F4", "14% CO + 40:60 = F4"),
    ("42293391_fig3", "A (upper right, 14% CO)", "PC:GMO=50:50"): (None, "Rop@F5", "14% CO + 50:50 = F5"),
    ("42293391_fig3", "A (upper right, 14% CO)", "PC:GMO=60:40"): (None, "Rop@F6", "14% CO + 60:40 = F6"),
    ("42293391_fig3", "A (lower left, 7% CO, first 12 h)", "PC:GMO=40:60"): (None, "Rop@F1", "前 12 h 放大图，同上"),
    ("42293391_fig3", "A (lower left, 7% CO, first 12 h)", "PC:GMO=50:50"): (None, "Rop@F2", "同上"),
    ("42293391_fig3", "A (lower left, 7% CO, first 12 h)", "PC:GMO=60:40"): (None, "Rop@F3", "同上"),
    ("42293391_fig3", "A (lower right, 14% CO, first 12 h)", "PC:GMO=40:60"): (None, "Rop@F4", "同上"),
    ("42293391_fig3", "A (lower right, 14% CO, first 12 h)", "PC:GMO=50:50"): (None, "Rop@F5", "同上"),
    ("42293391_fig3", "A (lower right, 14% CO, first 12 h)", "PC:GMO=60:40"): (None, "Rop@F6", "同上"),
    # 图例是每个透析袋里 0.5 g 制剂含的 MH 量（Methods）：5 / 7.5 / 10 mg = 10 / 15 / 20 mg/g
    ("30200615_fig4", "Main", "5 mg"): ("Effect of MH loading in F2", "F2", "5 mg / 0.5 g = 10 mg/g，即 F2"),
    ("30200615_fig4", "Main", "7.5mg"): ("Effect of MH loading in F2", "F2_15mg/g", "7.5 mg / 0.5 g = 15 mg/g"),
    ("30200615_fig4", "Main", "10mg"): ("Effect of MH loading in F2", "F2_20mg/g", "10 mg / 0.5 g = 20 mg/g"),
    ("30200615_fig4", "Inset", "5mg"): ("Effect of MH loading in F2", "F2", "同上，前 12 h 插图"),
    ("30200615_fig4", "Inset", "7.5mg"): ("Effect of MH loading in F2", "F2_15mg/g", "同上"),
    ("30200615_fig4", "Inset", "10mg"): ("Effect of MH loading in F2", "F2_20mg/g", "同上"),
    ("38335540_fig7", "A", "0 uM PLE"): ("DEX release without PLE", "Tri-C9_35kDaPEG_10_DEX", "0 µM PLE = 不加 PLE"),
}
# 交接包 J86BFIE7 和 PMC 42293391 是同一篇文章，图 3 的面板和图例相同，复用同一套人工映射
for (_tid, _pan, _leg), _v in list(MANUAL_SERIES.items()):
    if _tid == "42293391_fig3":
        MANUAL_SERIES[("J86BFIE7_fig3", _pan, _leg)] = _v

# 正文笼统说法和图上具体数值矛盾时，以图为准：(pmid, 实验名, 处方, 时间 h) -> 理由
TEXT_SUPERSEDE = {
    # 34547899 PBS 48 h 那条（正文"48 h 内完全释放"vs 图 7C 约 77.5%）已在正文裁定阶段解决（adjudicate.py RELEASE），不再需要
}

STOP = {"release", "released", "vitro", "vivo", "in", "of", "the", "and", "with", "w", "without", "from", "at", "by",
        "to", "for", "a", "an", "cumulative", "drug", "test", "study", "profile", "profiles", "formulation",
        "formulations", "gel", "gels", "on", "under", "using", "versus", "vs", "same", "experiment", "n"}


def _num(x):
    """数字归一：0.0 -> 0，2.0 -> 2，0.50 -> 0.5"""
    if re.fullmatch(r"\d+\.\d+", x):
        x = x.rstrip("0").rstrip(".")
    return x


def toks(text):
    t = str(text or "").lower().replace("w/", " with ").replace("α", "a")
    out = {_num(x) for x in re.findall(r"\d+(?:\.\d+)?|[a-z]+", t)}
    return {x for x in out if x not in STOP and (len(x) >= 2 or x.isdigit())}


def tok_in(tk, pool):
    """tk 是否出现在 pool 里：完全相同，或长度 ≥ 4 时互为子串（sFaSSGF ~ FaSSGF）。"""
    if tk in pool:
        return True
    return len(tk) >= 4 and any(len(q) >= 4 and (tk in q or q in tk) for q in pool)


def ltoks(s):
    s = str(s or "").lower().replace("α", "a").replace("β", "b").replace("–", "-")
    return frozenset(w for w in re.findall(r"[a-z]+|\d+(?:\.\d+)?", s) if w not in {"loaded", "with", "the", "and", "of"})


FIT = re.compile(r"\b(theory|theoretical|fit|fitted|fitting|model|simulat\w*|predicted|regression)\b", re.I)


def map_series(series, labels, universe, with_rank=False):
    """曲线 → 实验里的处方标签。按匹配质量依次试（rank 越小越可靠）：
      0 精确匹配；1 词元集合相同；2 字符相似度（MO2DO2 ≈ MO2D2，≥ 0.88 且领先第二名 0.1）；
      3 唯一的词元子集（GMO-SPC ⊆ GMO/SPC；F1 ⊆ F1 (PT:ET 8:2)）；4 唯一的包含匹配。
    拟合 / 理论曲线（Theory、fit、model…）不算数据，跳过。曲线名正好是本图其他实验的处方名时不做模糊匹配。
    只有一条曲线和一个处方时直接对上。"""
    nl = {norm(l): l for l in labels}
    nu = {norm(l) for l in universe}
    tl = {l: ltoks(l) for l in labels}
    out = {}
    for i, se in enumerate(series):
        cands = [c for c in (se.get("label"), se.get("label_agy"), se.get("legend")) if c]
        if FIT.search(str(se.get("legend") or "")) or FIT.search(str(se.get("style") or "")[:40]):
            continue
        hit = next(((nl[norm(c)], 0) for c in cands if norm(c) in nl), None)
        if not hit and not any(norm(c) in nu for c in cands):
            for c in cands:
                tc = ltoks(c)
                same = [l for l, tt in tl.items() if tt == tc]
                if len(same) == 1:
                    hit = (same[0], 1)
                    break
            if not hit and cands:
                c = norm(cands[-1] if se.get("legend") else cands[0])
                sc = sorted(((difflib.SequenceMatcher(None, c, k).ratio(), l) for k, l in nl.items() if k), reverse=True)
                if c and sc and sc[0][0] >= 0.88 and (len(sc) == 1 or sc[0][0] - sc[1][0] >= 0.1):
                    hit = (sc[0][1], 2)
            if not hit:
                for c in cands:
                    tc = ltoks(c)
                    if len(tc) >= 1:
                        sub = [l for l, tt in tl.items() if (tc <= tt and len(tc) >= 1 and len(tt) > len(tc))
                               or (len(tt) >= 2 and tt <= tc)]
                        if len(sub) == 1:
                            hit = (sub[0], 3)
                            break
            if not hit:
                for c in cands:
                    if len(norm(c)) >= 2:
                        m = [l for k, l in nl.items() if k and (norm(c) in k or k in norm(c))]
                        if len(m) == 1:
                            hit = (m[0], 4)
                            break
        if hit:
            out[i] = hit
    if not out and len(series) == 1 and len(labels) == 1 and not FIT.search(str(series[0].get("legend") or "")):
        out[0] = (labels[0], 5)
    return out if with_rank else {i: v[0] for i, v in out.items()}


def pick_by_condition(cands, own, sib_only):
    """同一面板里同一处方有多条曲线（不同介质 / 条件）时，按图例里的条件词选：
    必须包含本实验名里出现、且在这些图例里用到的词；不能含只属于同图其他实验的词。"""
    vocab = set().union(*[toks(se.get("legend")) for _, _, se in cands]) if cands else set()
    req = {tk for tk in vocab if tok_in(tk, own)}
    forb = {tk for tk in vocab if tok_in(tk, sib_only) and not tok_in(tk, own)}
    keep = []
    for c in cands:
        lt = toks(c[2].get("legend"))
        if req <= lt and not (lt & forb):
            keep.append(c)
    return keep


def same_curve(a, b, span):
    """两条曲线在共同时间点上的值都差 ≤ 轴跨度 3% → 同一组数据画了两次。"""
    pa = {round(p["t_h"], 3): p["y"] for p in a["points"] if p.get("t_h") is not None and p.get("y") is not None}
    pb = {round(p["t_h"], 3): p["y"] for p in b["points"] if p.get("t_h") is not None and p.get("y") is not None}
    common = set(pa) & set(pb)
    return len(common) >= 3 and all(abs(pa[k] - pb[k]) <= 0.03 * (span or 100) for k in common)


def main():
    src, figp, dst, csv_dir = sys.argv[1:5]
    d = json.load(open(src, encoding="utf-8"))
    F = json.load(open(figp, encoding="utf-8"))
    P = {p["pmid"]: p for p in d["papers"]}
    os.makedirs(csv_dir, exist_ok=True)
    curve_rows, unmapped, valid, mark_rows, grid_rows, ambiguous, superseded = [], [], [], [], [], [], []
    n_added = collections.Counter()
    for task in F["tasks"]:
        pmid = task["task_id"].split("_")[0]
        fig = task["task_id"].split("_fig")[1]
        p = P.get(pmid)
        if not p:
            continue
        # 释放速率面板（每日释放量、通量）不是累计释放，不并进累计释放点
        RATE = re.compile(r"per\s*day|/\s*day|daily|per\s*hour|release\s*rate|rate\s*of\s*release|flux|/\s*h\b|%\s*/\s*d", re.I)
        rel_panels = [x for x in task["panels"] if x.get("kind") == "release" and x.get("series")
                      and not RATE.search(str(x.get("y_title") or ""))]
        used_series = set()
        sib = [t for t in p.get("release", []) if any(n == fig for n, _ in refs(t.get("figure")))]
        universe = {l for t in sib for l in (t.get("labels") or [])}
        manual = {}                                           # (id(pan), i) -> (test, label, why)
        for pan in rel_panels:
            for i, se in enumerate(pan["series"]):
                m = MANUAL_SERIES.get((task["task_id"], str(pan.get("panel")), se.get("legend")))
                if m:
                    manual[(id(pan), i)] = m
        for t in sib:
            rr = [(n, pan) for n, pan in refs(t.get("figure")) if n == fig]
            letters = set()
            for _, pan in rr:
                letters |= panel_letters(pan)
            def lead(pn):
                m = re.match(r"\s*([A-Za-z])(?![A-Za-z])", str(pn or ""))
                return m.group(1).upper() if m else None
            cand = [x for x in rel_panels if not letters or (x.get("panel") or "").strip().upper() in letters
                    or lead(x.get("panel")) in letters]
            if not cand and len(rel_panels) == 1:
                cand = rel_panels
            labels = list(dict.fromkeys(list(t.get("labels") or []) + [q["label"] for q in t.get("points", [])]))
            # 条件词先只看实验名（介质描述里常有"0.02% 叠氮钠"这类干扰数字），配不上再加介质描述
            own_n = toks(t.get("test"))
            sib_n = set().union(*[toks(s2.get("test")) for s2 in sib if s2 is not t]) - own_n if len(sib) > 1 else set()
            own = own_n | toks(t.get("medium"))
            sib_only = set().union(*[toks(f"{s2.get('test')} {s2.get('medium') or ''}") for s2 in sib if s2 is not t]) - own \
                if len(sib) > 1 else set()
            text_pts = collections.defaultdict(list)
            for q in t.get("points", []):
                if not q.get("digitized"):
                    text_pts[q["label"]].append(q)
            # 每个处方在各面板里对上的曲线（人工映射优先）
            per = collections.defaultdict(lambda: collections.defaultdict(list))   # label -> panel -> [(pan, i, se)]
            rank = {}
            for pan in cand:
                auto = map_series(pan["series"], labels, universe, with_rank=True)
                for i, se in enumerate(pan["series"]):
                    key = (id(pan), i)
                    if key in manual:
                        mt, ml, _ = manual[key]
                        if (mt is None or mt == t.get("test")) and ml in labels:
                            per[ml][id(pan)].append((pan, i, se))
                            rank[key] = -1
                        continue
                    if i in auto:
                        lab_i, rk = auto[i]
                        per[lab_i][id(pan)].append((pan, i, se))
                        rank[key] = rk
            for lab_i, by_pan_i in per.items():                 # 同一面板同一标签多条曲线：只留匹配质量最好的
                for pid, cs in by_pan_i.items():
                    if len(cs) > 1:
                        best = min(rank.get((id(c[0]), c[1]), 9) for c in cs)
                        by_pan_i[pid] = [c for c in cs if rank.get((id(c[0]), c[1]), 9) == best]
            for lab, by_pan in per.items():
                chosen = []
                for pid, cs in by_pan.items():
                    man = [c for c in cs if (id(c[0]), c[1]) in manual]
                    keep = man
                    if not keep:
                        keep = pick_by_condition(cs, own_n, sib_n) if (own_n and len(sib) > 1) else []
                        if len(keep) != 1:
                            keep = pick_by_condition(cs, own, sib_only)
                    if len(keep) == 1:
                        chosen.append(keep[0])
                    elif len(keep) > 1:
                        for pan, i, se in cs:
                            used_series.add((id(pan), i))
                        ambiguous.append({"task_id": task["task_id"], "test": t.get("test"), "label": lab,
                                          "panels": str(cs[0][0].get("panel")),
                                          "why": "same panel, several curves: " + "; ".join(str(c[2].get("legend")) for c in keep)})
                    else:
                        for pan, i, se in cs:
                            used_series.add((id(pan), i))
                hs = [(pan, i) for pan, i, se in chosen]
                if len(hs) > 1:
                    def xs(h):
                        r = h[0].get("x_range") or [None, None]
                        return (r[1] - r[0]) if None not in r else 0
                    ys_ = sorted((h[0].get("y_span") or 0) for h in hs)
                    xs_ = sorted(xs(h) for h in hs)
                    if (ys_[0] and ys_[-1] / ys_[0] >= 2) or (xs_[0] and xs_[-1] / xs_[0] >= 2):
                        # 主图 + 局部放大（y 或 x 方向）：同一时间点取放大的那个面板
                        hs = sorted(hs, key=lambda h: (h[0].get("y_span") or 1e9) * (xs(h) or 1e9))
                    elif all(same_curve(hs[0][0]["series"][hs[0][1]], h[0]["series"][h[1]], hs[0][0].get("y_span"))
                             for h in hs[1:]):
                        pass                                   # 同一组数据在两个面板各画了一次：按时间去重即可
                    else:
                        for pan, i in hs:
                            used_series.add((id(pan), i))
                        ambiguous.append({"task_id": task["task_id"], "test": t.get("test"), "label": lab,
                                          "panels": "; ".join(str(h[0].get("panel")) for h in hs),
                                          "why": "same label in several panels with different data"})
                        continue
                taken = set()
                for pan, i in hs:
                    se = pan["series"][i]
                    used_series.add((id(pan), i))
                    for pt in se["points"]:
                        conf = pt["conf"]
                        tk = None if pt.get("t_h") is None else round(pt["t_h"], 3)
                        if tk is not None and tk in taken:
                            continue
                        row = {"pmid": pmid, "task_id": task["task_id"], "panel": pan.get("panel"), "test": t.get("test"),
                               "label": lab, "legend": se.get("legend"), "x": pt.get("x"), "x_unit": pan.get("x_unit"),
                               "t_h": pt.get("t_h"), "y": pt.get("y"), "y_unit": pan.get("y_unit"), "y_err": pt.get("y_err"),
                               "y_codex": pt.get("y_codex"), "y_agy": pt.get("y_agy"), "conf": conf,
                               "selfcheck_fail": pt.get("selfcheck_fail")}
                        curve_rows.append(row)
                        if conf in ("conflict", "dropped") or pt.get("y") is None or pt.get("t_h") is None:
                            continue
                        taken.add(tk)
                        src_ = f"Fig {fig}{pan.get('panel') or ''} (digitized)"
                        if (pan.get("y_unit") or "").strip() != "%":
                            t.setdefault("points_fig_raw", []).append({"label": lab, "t_h": round(pt["t_h"], 4),
                                                                       "value": pt["y"], "unit": pan.get("y_unit"),
                                                                       "sd": pt.get("y_err"), "src": src_, "conf": "fig:" + conf})
                            n_added["raw_unit"] += 1
                            continue
                        dup = [q for q in text_pts.get(lab, []) if abs(q["t_h"] - pt["t_h"]) <= max(0.01 * q["t_h"], 0.05)]
                        for q in list(dup):
                            why = TEXT_SUPERSEDE.get((pmid, t.get("test"), lab, round(q["t_h"], 2)))
                            if why:
                                q["conf"], q["superseded_reason"] = "superseded_by_figure", why
                                dup.remove(q)
                                superseded.append({"pmid": pmid, "test": t.get("test"), "label": lab, "t_h": q["t_h"],
                                                   "text_pct": q.get("pct"), "fig_pct": pt["y"], "reason": why})
                        rec = {"label": lab, "t_raw": pt["x"], "t_unit": pan.get("x_unit"), "t_h": round(pt["t_h"], 4),
                               "op": "≈", "pct": round(pt["y"], 2), "pct_hi": None, "sd": pt.get("y_err"),
                               "src": src_, "conf": "fig:" + conf, "tol": TOL["both" if conf == "both" else "adjudicated" if conf.startswith("adjudicated") else "single"],
                               "digitized": True}
                        if dup:
                            rec["dup_of_text"] = True
                            for q in dup:
                                if q.get("op") in ("=", "≈") and q.get("pct") is not None:
                                    valid.append({"pmid": pmid, "task_id": task["task_id"], "label": lab, "t_h": q["t_h"],
                                                  "text_op": q.get("op"), "text_pct": q["pct"], "fig_pct": pt["y"],
                                                  "fig_codex": pt.get("y_codex"), "fig_agy": pt.get("y_agy"), "conf": conf})
                        t["points"].append(rec)
                        n_added["dup_of_text" if dup else "added"] += 1
        for pan in rel_panels:
            for i, se in enumerate(pan["series"]):
                if (id(pan), i) not in used_series:
                    unmapped.append({"task_id": task["task_id"], "panel": pan.get("panel"), "legend": se.get("legend"),
                                     "label": se.get("label"), "n_points": len(se["points"])})
        # 相图
        for pan in task["panels"]:
            if "grid" not in pan:
                continue
            p.setdefault("phase_fig", []).append({"fig": f"Fig {fig}{pan.get('panel') or ''}", "type": pan.get("type"),
                                                  "components": pan.get("components"), "marks": pan.get("marks"),
                                                  "grid": pan.get("grid"), "stats": pan.get("stats")})
            comps = pan.get("components")
            for m in pan.get("marks") or []:
                mark_rows.append({"pmid": pmid, "fig": f"Fig {fig}{pan.get('panel') or ''}", "type": pan.get("type"),
                                  "conf": m.get("conf"), "comp": json.dumps(m.get("comp"), ensure_ascii=False) if m.get("comp") else "",
                                  "x": m.get("x"), "y": m.get("y"),
                                  "axes": json.dumps(comps, ensure_ascii=False) if isinstance(comps, dict) else "",
                                  "phase": m.get("phase"), "phase_raw": m.get("phase_raw"),
                                  "phase_codex": m.get("phase_codex"), "phase_agy": m.get("phase_agy")})
            for g in pan.get("grid") or []:
                if not g.get("phase"):
                    continue
                grid_rows.append({"pmid": pmid, "fig": f"Fig {fig}{pan.get('panel') or ''}", "type": pan.get("type"),
                                  "comp": json.dumps(g.get("comp"), ensure_ascii=False) if g.get("comp") else "",
                                  "x": g.get("x"), "y": g.get("y"),
                                  "axes": json.dumps(comps, ensure_ascii=False) if isinstance(comps, dict) else "",
                                  "phase": g["phase"], "raw": g.get("raw"), "conf": g["conf"],
                                  "phase_disagree": g.get("phase_disagree"), "near_boundary": g["near_boundary"],
                                  "raw_codex": g.get("raw_codex"), "raw_agy": g.get("raw_agy")})
    d["schema"] = "lc_extract_v1_adjudicated+fig"
    json.dump(d, open(dst, "w", encoding="utf-8"), ensure_ascii=False, indent=1)

    def wcsv(name, rows):
        if not rows:                         # 没有数据时删掉上一次留下的旧表，免得被当成本次结果
            if os.path.exists(os.path.join(csv_dir, name)):
                os.remove(os.path.join(csv_dir, name))
            return
        keys = list(dict.fromkeys(k for r in rows for k in r))
        with open(os.path.join(csv_dir, name), "w", encoding="utf-8-sig", newline="") as f:
            w = csv.DictWriter(f, keys)
            w.writeheader()
            w.writerows(rows)

    seen, vv = set(), []
    for v in valid:                      # 正文里同一点可能出现两次（两个模型各记一次），去重
        k = (v["task_id"], v["label"], round(v["t_h"], 3), v["text_pct"])
        if k not in seen:
            seen.add(k)
            vv.append(v)
    valid = vv
    wcsv("release_curves_digitized.csv", curve_rows)
    wcsv("release_series_unmapped.csv", unmapped)
    wcsv("release_series_ambiguous.csv", ambiguous)
    wcsv("text_superseded_by_figure.csv", superseded)
    wcsv("digitize_vs_text.csv", valid)
    wcsv("phase_marks_digitized.csv", mark_rows)
    wcsv("phase_grid_digitized.csv", grid_rows)
    # 扒图误差（和正文数值对比）
    err = collections.defaultdict(list)
    for v in valid:
        for k in ("fig_pct", "fig_codex", "fig_agy"):
            if v.get(k) is not None and v["text_op"] == "=":
                err[k].append(abs(v[k] - v["text_pct"]))
    print(f"release points added: {dict(n_added)}; unmapped series: {len(unmapped)}; ambiguous: {len(ambiguous)}; "
          f"phase marks: {len(mark_rows)}, grid points: {len(grid_rows)}")
    for k, v in err.items():
        v.sort()
        print(f"  |{k} - text| n={len(v)} median={v[len(v)//2]:.2f} p90={v[int(len(v)*0.9)]:.2f} max={v[-1]:.2f}")


if __name__ == "__main__":
    main()
