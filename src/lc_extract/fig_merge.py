"""合并两个模型的扒图结果，逐点标注置信度，并画叠加图。

用法：python3 -I src/lc_extract/fig_merge.py <codex_dir> <agy_dir> <prep_dir> <out_json> [--overlay DIR] [--ids ids.txt]

释放曲线：
  - 面板按 (面板号, 类型) 对齐；只有一个同类面板时直接对齐
  - 曲线先按标签 / 图例对齐，剩下的按像素位置最近的配对
  - 点按 x 对齐（x 轴跨度的 2% 以内），y 相差 ≤ 轴跨度的 3% 记 both，取两者均值；否则 conflict，两个值都留
  - 只有一边有的点记 single:<model>
  - 每个点还查自洽：像素换算值和读数相差 > 轴跨度 3% 时标 selfcheck_fail
相图：两边各自的相区换算后在网格上采样，同一网格点两边相态一致才算 both（见 phase_grid）。
"""
import argparse, json, math, os, re, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import numpy as np  # noqa: E402
from fig_calib import Axis, Ternary, _f, axes_of, overlay  # noqa: E402
from fig_phase import phase_points  # noqa: E402

TOL_Y = 0.03
TOL_X = 0.02
T_FACTOR = {"s": 1 / 3600, "sec": 1 / 3600, "min": 1 / 60, "h": 1, "hr": 1, "d": 24, "day": 24, "week": 168,
            "wk": 168}


def norm(s):
    return re.sub(r"[^a-z0-9%+.]", "", str(s or "").lower().replace("α", "a").replace("β", "b"))


def to_hours(x, unit):
    x = _f(x)
    if x is None:
        return None
    u = (unit or "").lower()
    if u == "sqrt_h":
        return x * x
    if u == "sqrt_min":
        return x * x / 60
    return x * T_FACTOR[u] if u in T_FACTOR else None


def load(d, tid):
    p = os.path.join(d, f"{tid}.json")
    return json.load(open(p, encoding="utf-8")) if os.path.exists(p) else None


def panel_key(p):
    return (norm(p.get("panel")).upper(), p.get("kind"))


def bbox(p):
    b = p.get("plot_bbox_px") or []
    b = [_f(v) for v in b] if isinstance(b, list) and len(b) == 4 else []
    if len(b) != 4 or None in b:
        return None
    x0, y0, x1, y1 = b
    return (min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))


def iou(a, b):
    if not a or not b:
        return 0.0
    ix = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = ix * iy
    ua = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / ua if ua > 0 else 0.0


RELEASE_Y = re.compile(r"releas|dissol|permeat|cumulative", re.I)


def fill_kind(A, B):
    """模型漏写面板类型（kind 为空）时补上：另一个模型同名面板的类型优先，否则按 y 轴标题推断释放曲线。
    kind 参与面板配对，空着会让两个模型的同一面板配不上、读数也不进释放数据。"""
    other = {}
    for R in (A, B):
        for p in (R or {}).get("panels") or []:
            if p.get("kind"):
                other.setdefault(norm(p.get("panel")).upper(), p["kind"])
    for R in (A, B):
        for p in (R or {}).get("panels") or []:
            if not p.get("kind"):
                yt = (p.get("y_axis") or {}).get("title") or ""
                p["kind"] = other.get(norm(p.get("panel")).upper()) or ("release" if RELEASE_Y.search(yt) else None)
                p["kind_filled"] = True


def match_panels(A, B):
    """先按绘图区位置重叠（IoU）对齐面板，再按面板号，最后"同类面板各只有一个"时直接对齐。"""
    pa, pb = A.get("panels") or [], B.get("panels") or []
    pairs, ua, ub = {}, set(), set()
    cand = sorted(((iou(bbox(x), bbox(y)), i, j) for i, x in enumerate(pa) for j, y in enumerate(pb)
                   if x.get("kind") == y.get("kind")), reverse=True)
    for v, i, j in cand:
        if v >= 0.3 and i not in ua and j not in ub:
            pairs[i] = j; ua.add(i); ub.add(j)
    for i, x in enumerate(pa):
        if i in ua:
            continue
        j = next((j for j, y in enumerate(pb) if j not in ub and panel_key(y) == panel_key(x)), None)
        if j is None:
            same_a = [k for k, y in enumerate(pa) if y.get("kind") == x.get("kind") and k not in ua]
            same_b = [k for k, y in enumerate(pb) if y.get("kind") == x.get("kind") and k not in ub]
            if len(same_a) == 1 and len(same_b) == 1:
                j = same_b[0]
        if j is not None:
            pairs[i] = j; ua.add(i); ub.add(j)
    out = [(x, pb[pairs[i]] if i in pairs else None) for i, x in enumerate(pa)]
    out += [(None, y) for j, y in enumerate(pb) if j not in ub]
    return out


def series_px(se):
    return [(float(p["px"][0]), float(p["px"][1])) for p in se.get("points") or []
            if isinstance(p.get("px"), list) and len(p["px"]) == 2 and _f(p["px"][0]) is not None and _f(p["px"][1]) is not None]


def same_label(x, y):
    return bool((x.get("label") and norm(x.get("label")) == norm(y.get("label"))) or
                (x.get("legend") and norm(x.get("legend")) == norm(y.get("legend"))))


def match_series(sa, sb):
    """先按像素位置配对（同一条曲线在两个模型里应落在同样的像素上），标签一致的给一点优先；
    没有像素的再按标签配。返回 (配对, 只在 A 的, 只在 B 的)，配对里带标签是否一致。"""
    pairs, ua, ub = [], set(), set()
    cand = []
    for i, x in enumerate(sa):
        px = series_px(x)
        for j, y in enumerate(sb):
            py = series_px(y)
            if px and py:
                dd = (np.mean([min(math.dist(a, b) for b in py) for a in px]) +
                      np.mean([min(math.dist(a, b) for b in px) for a in py])) / 2
                cand.append((dd * (0.5 if same_label(x, y) else 1.0), i, j))
    for dd, i, j in sorted(cand):
        if i not in ua and j not in ub and dd < 15:
            pairs.append((i, j, same_label(sa[i], sb[j]))); ua.add(i); ub.add(j)
    for i, x in enumerate(sa):
        if i in ua:
            continue
        for j, y in enumerate(sb):
            if j not in ub and same_label(x, y) and not (series_px(x) and series_px(y)):
                pairs.append((i, j, True)); ua.add(i); ub.add(j)
                break
    return pairs, [i for i in range(len(sa)) if i not in ua], [j for j in range(len(sb)) if j not in ub]


def selfcheck(pt, ya):
    px = pt.get("px") or [None, None]
    y = _f(pt.get("y"))
    if not ya.ok or y is None or len(px) != 2 or _f(px[1]) is None:
        return None
    return abs(ya.to_value(float(px[1])) - y) / (ya.span() or 1)


def merge_series(x, y, xa, ya, xb, yb, na, nb):
    span_x = (xa.span() if xa.ok and xa.scale != "categorical" else None)
    span_y = ya.span() if ya.ok else None
    pts, used = [], set()
    pb = y.get("points") or [] if y else []
    pa_ = x.get("points") or []
    # 点按 x 最接近的配对（贪心，先配差最小的）；线性轴容差为 x 跨度的 1.5%，分类轴要求同一类
    tol = (TOL_X * 0.75 * span_x) if span_x else None
    cand = []
    for ia, p in enumerate(pa_):
        xv = _f(p.get("x"))
        for jb, r in enumerate(pb):
            xr = _f(r.get("x"))
            if xv is None or xr is None:
                continue
            dx = abs(xr - xv)
            if (tol is not None and dx <= tol) or (tol is None and dx <= 1e-6 + 0.01 * abs(xv)):
                cand.append((dx, ia, jb))
    pair = {}
    for dx, ia, jb in sorted(cand):
        if ia not in pair and jb not in used:
            pair[ia] = jb
            used.add(jb)
    for ia, p in enumerate(pa_):
        xv, yv = _f(p.get("x")), _f(p.get("y"))
        q = pair.get(ia)
        sc_a = selfcheck(p, ya)
        rec = {"x": xv, "y_" + na: yv, "y_err": _f(p.get("y_err")), "selfcheck_" + na: None if sc_a is None else round(sc_a, 4)}
        if q is None:
            rec.update({"y": yv, "conf": f"single:{na}"})
        else:
            r = pb[q]
            yr = _f(r.get("y"))
            sc_b = selfcheck(r, yb)
            rec["y_" + nb] = yr
            rec["selfcheck_" + nb] = None if sc_b is None else round(sc_b, 4)
            if yv is not None and yr is not None and span_y and abs(yv - yr) <= TOL_Y * span_y:
                rec.update({"y": round((yv + yr) / 2, 4), "conf": "both"})
            else:
                rec.update({"y": None, "conf": "conflict"})
        rec["selfcheck_fail"] = any((rec.get(k) or 0) > TOL_Y for k in ("selfcheck_" + na, "selfcheck_" + nb))
        pts.append(rec)
    for j, r in enumerate(pb):
        if j not in used:
            sc_b = selfcheck(r, yb)
            pts.append({"x": _f(r.get("x")), "y": _f(r.get("y")), "y_" + nb: _f(r.get("y")), "y_err": _f(r.get("y_err")),
                        "selfcheck_" + nb: None if sc_b is None else round(sc_b, 4), "conf": f"single:{nb}",
                        "selfcheck_fail": (sc_b or 0) > TOL_Y})
    pts.sort(key=lambda r: (r["x"] is None, r["x"] or 0))
    return pts


def merge_xy(pa, pb, na, nb):
    base = pa or pb
    xa, ya = axes_of(pa or {})
    xb, yb = axes_of(pb or {})
    X, Y = (xa, ya) if xa.ok and ya.ok else (xb, yb)
    out = {"panel": base.get("panel"), "kind": base.get("kind"),
           "x_title": X.title if X.ok else None, "x_unit": X.unit if X.ok else None, "x_scale": X.scale if X.ok else None,
           "y_title": Y.title if Y.ok else None, "y_unit": Y.unit if Y.ok else None,
           "y_span": Y.span() if Y.ok else None, "x_range": [X.vmin, X.vmax] if X.ok else None,
           "quality": {na: (pa or {}).get("quality"), nb: (pb or {}).get("quality")},
           "note": {na: (pa or {}).get("note"), nb: (pb or {}).get("note")},
           "axis_agree": None, "series": []}
    if xa.ok and xb.ok and ya.ok and yb.ok:
        out["axis_agree"] = (norm(xa.unit) == norm(xb.unit) and norm(ya.unit) == norm(yb.unit)
                             and abs(ya.span() - yb.span()) <= 0.05 * max(ya.span(), yb.span()))
    sa, sb = (pa or {}).get("series") or [], (pb or {}).get("series") or []
    if pa and pb:
        pairs, ra, rb = match_series(sa, sb)
    else:
        pairs, ra, rb = [], list(range(len(sa))), list(range(len(sb)))
    for i, j, lab_ok in pairs:
        x, y = sa[i], sb[j]
        out["series"].append({"label": x.get("label") or y.get("label"), "legend": x.get("legend") or y.get("legend"),
                              "label_" + nb: y.get("label"), "legend_" + nb: y.get("legend"), "label_agree": lab_ok,
                              "style": x.get("style"), "match": "paired",
                              "points": merge_series(x, y, xa, ya, xb, yb, na, nb)})
    for i in ra:
        x = sa[i]
        out["series"].append({"label": x.get("label"), "legend": x.get("legend"), "style": x.get("style"),
                              "match": f"single:{na}", "points": merge_series(x, None, xa, ya, xb, yb, na, nb)})
    for j in rb:
        y = sb[j]
        out["series"].append({"label": y.get("label"), "legend": y.get("legend"), "style": y.get("style"),
                              "match": f"single:{nb}", "points": merge_series(y, None, xb, yb, xa, ya, nb, na)})
    if out["kind"] == "release":
        for se in out["series"]:
            for p in se["points"]:
                p["t_h"] = None if p["x"] is None else to_hours(p["x"], out["x_unit"])
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("codex_dir")
    ap.add_argument("agy_dir")
    ap.add_argument("prep_dir")
    ap.add_argument("out_json")
    ap.add_argument("--overlay")
    ap.add_argument("--ids")
    a = ap.parse_args()
    ids = ([l.strip() for l in open(a.ids) if l.strip()] if a.ids else
           sorted({f[:-5] for d in (a.codex_dir, a.agy_dir) if os.path.isdir(d) for f in os.listdir(d) if f.endswith(".json")}))
    out = []
    stats = {"points": 0, "both": 0, "conflict": 0, "single": 0, "selfcheck_fail": 0}
    pstats = {}
    for tid in ids:
        A, B = load(a.codex_dir, tid), load(a.agy_dir, tid)
        if not A and not B:
            continue
        if a.overlay:
            os.makedirs(a.overlay, exist_ok=True)
            for nm, R in (("codex", A), ("agy", B)):
                if R:
                    try:
                        overlay(os.path.join(a.prep_dir, tid, "original.png"), R,
                                os.path.join(a.overlay, f"{tid}.{nm}.jpg"), f"{nm}  {tid}")
                    except Exception as e:
                        print("overlay fail", tid, nm, e)
        rec = {"task_id": tid, "models": [m for m, R in (("codex", A), ("agy", B)) if R], "panels": [],
               "skipped_panels": (A or B).get("skipped_panels"), "flags": {"codex": (A or {}).get("flags"), "agy": (B or {}).get("flags")},
               "raw": {"codex": A, "agy": B}}
        fill_kind(A, B)
        for pa, pb in match_panels(A or {}, B or {}):
            kind = (pa or pb).get("kind")
            if kind in ("release", "phase_xy") or (pa or pb).get("series"):
                m = merge_xy(pa, pb, "codex", "agy")
                rec["panels"].append(m)
                for se in m["series"]:
                    for p in se["points"]:
                        stats["points"] += 1
                        c = p["conf"]
                        stats["both" if c == "both" else "conflict" if c == "conflict" else "single"] += 1
                        stats["selfcheck_fail"] += bool(p.get("selfcheck_fail"))
            else:
                ph = phase_points(pa, pb, "codex", "agy")
                rec["panels"].append({"panel": (pa or pb).get("panel"), "kind": kind,
                                      "quality": {"codex": (pa or {}).get("quality"), "agy": (pb or {}).get("quality")},
                                      "note": {"codex": (pa or {}).get("note"), "agy": (pb or {}).get("note")},
                                      "regions": {"codex": [(r.get("raw"), r.get("phase")) for r in (pa or {}).get("regions") or []],
                                                  "agy": [(r.get("raw"), r.get("phase")) for r in (pb or {}).get("regions") or []]},
                                      **ph})
                for k, v in ph["stats"].items():
                    pstats[k] = pstats.get(k, 0) + v
                for m in ph["marks"]:
                    k = "marks_" + m["conf"].split(":")[0]
                    pstats[k] = pstats.get(k, 0) + 1
        out.append(rec)
    json.dump({"schema": "lc_fig_v1_merged", "tasks": out, "stats": stats, "phase_stats": pstats},
              open(a.out_json, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(f"merged {len(out)} tasks; xy points: {stats}; phase grid: {pstats}")


if __name__ == "__main__":
    main()
