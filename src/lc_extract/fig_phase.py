"""相图扒图结果 → "组成 → 相态" 数据点。

两类点：
  - marks：图上画出的实测组成点（符号），换算成组成后直接用，最有价值
  - grid：在相区多边形上按网格采样（三元图每 5%，温度–组成图约 20×20），给相态模型补覆盖面
每个网格点分别用两个模型的相区判相态：一致 → both；只有一边有 → single；不一致 → conflict。
离相界太近（三元图 < 2.5%，二元图 < 轴跨度 2.5%）的点标 near_boundary，建模时可剔除。
"""
import math, re
import numpy as np
from fig_calib import Axis, Ternary, _f

PH_ALIAS = {"lamellar": "Lalpha", "la": "Lalpha", "lα": "Lalpha", "hexagonal": "H2", "hii": "H2", "h2": "H2",
            "cubic": "cubic_unspecified", "v2": "cubic_unspecified", "q": "cubic_unspecified", "l2": "L2",
            "l1": "L1", "microemulsion": "ME", "me": "ME", "iso": "isotropic", "lc": "LC_unspecified"}


def nphase(p):
    s = str(p or "").strip()
    return PH_ALIAS.get(s.lower(), s) if s else None


def polys(panel, to_xy):
    """相区多边形（像素） → [(phase, raw, np.array 像素顶点)]"""
    out = []
    for rg in panel.get("regions") or []:
        pts = [(float(a), float(b)) for a, b in (rg.get("polygon_px") or [])
               if _f(a) is not None and _f(b) is not None]
        if len(pts) >= 3:
            out.append((nphase(rg.get("phase")), rg.get("raw"), np.array(pts)))
    return out


def inside(pt, poly):
    x, y = pt
    n, c = len(poly), False
    for i in range(n):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % n]
        if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / (y2 - y1 + 1e-12) + x1:
            c = not c
    return c


def seg_dist(p, a, b):
    p, a, b = np.asarray(p), np.asarray(a), np.asarray(b)
    ab = b - a
    t = np.clip(np.dot(p - a, ab) / (np.dot(ab, ab) + 1e-12), 0, 1)
    return float(np.linalg.norm(p - (a + t * ab)))


def area(poly):
    x, y = poly[:, 0], poly[:, 1]
    return 0.5 * abs(np.dot(x, np.roll(y, 1)) - np.dot(y, np.roll(x, 1)))


def classify(px, P, snap=0.0):
    """像素点落在哪个相区；多个相区重叠时取面积最小的；返回 (phase, raw, 到最近相界的像素距离)。
    不在任何相区内、但离某个相区边界不超过 snap 像素（多见于三元图的边上）→ 归到最近的相区，raw 前加 "~"。"""
    hits = [(area(poly), ph, raw) for ph, raw, poly in P if inside(px, poly)]
    best = (math.inf, None, None)
    for ph, raw, poly in P:
        for i in range(len(poly)):
            dd = seg_dist(px, poly[i], poly[(i + 1) % len(poly)])
            if dd < best[0]:
                best = (dd, ph, raw)
    dmin = best[0]
    if not hits:
        if dmin <= snap:
            return best[1], "~" + str(best[2]), dmin
        return None, None, dmin
    _, ph, raw = min(hits, key=lambda h: h[0])
    return ph, raw, dmin


def ternary_grid(step=5):
    n = int(round(100 / step))
    for i in range(n + 1):
        for j in range(n + 1 - i):
            a, b = round(i * step, 4), round(j * step, 4)
            yield a, b, round(100 - a - b, 4)


def _rk(r):
    return re.sub(r"[^a-z0-9+]", "", str(r or "").lstrip("~").lower().replace("α", "a"))


def pair_marks(marks, typ, na, nb, comps):
    """两个模型读到的实测点按位置配对：三元图组成各分量差 ≤ 2.5，二元图两轴差 ≤ 轴跨度 2%。
    配上且相态（原始标签或标准相态）一致 → both；配上但相态不同 → conflict；只有一边 → single。"""
    A = [m for m in marks if m["by"] == na]
    B = [m for m in marks if m["by"] == nb]
    if typ == "binary" and marks:
        xs = [m["x"] for m in marks]
        ys = [m["y"] for m in marks]
        sx, sy = (max(xs) - min(xs)) or 1.0, (max(ys) - min(ys)) or 1.0

    def dist(a, b):
        if typ == "ternary":
            return max(abs(a["comp"][k] - b["comp"].get(k, 1e9)) for k in a["comp"]) / 2.5
        return max(abs(a["x"] - b["x"]) / sx, abs(a["y"] - b["y"]) / sy) / 0.02

    cand = sorted((dist(a, b), i, j) for i, a in enumerate(A) for j, b in enumerate(B))
    ua, ub, out = set(), set(), []
    for dd, i, j in cand:
        if dd <= 1 and i not in ua and j not in ub:
            ua.add(i); ub.add(j)
            a, b = A[i], B[j]
            same = (_rk(a.get("phase_raw")) and _rk(a.get("phase_raw")) == _rk(b.get("phase_raw"))) or \
                   (a.get("phase") and a.get("phase") == b.get("phase"))
            rec = {"conf": "both" if same else "conflict", "phase": a.get("phase") if same else None,
                   "phase_raw": a.get("phase_raw"), "phase_" + na: a.get("phase"), "phase_" + nb: b.get("phase"),
                   "phase_raw_" + nb: b.get("phase_raw")}
            if same and a.get("phase") != b.get("phase"):
                rec["phase_disagree"] = True
            if typ == "ternary":
                rec["comp"] = {k: round((a["comp"][k] + b["comp"].get(k, a["comp"][k])) / 2, 1) for k in a["comp"]}
            else:
                rec["x"], rec["y"] = round((a["x"] + b["x"]) / 2, 3), round((a["y"] + b["y"]) / 2, 3)
            out.append(rec)
    for nm, L, U in ((na, A, ua), (nb, B, ub)):
        for i, m in enumerate(L):
            if i not in U:
                rec = {"conf": f"single:{nm}", "phase": m.get("phase"), "phase_raw": m.get("phase_raw")}
                rec.update({k: m[k] for k in ("comp", "x", "y") if k in m})
                out.append(rec)
    return out


def phase_points(pa, pb, na="codex", nb="agy", step=5):
    """两个模型同一面板的相图 → marks + grid 点。"""
    out = {"type": None, "components": None, "marks": [], "grid": [], "stats": {}}
    A, B = pa or {}, pb or {}
    ta, tb = Ternary(A.get("ternary")), Ternary(B.get("ternary"))
    if ta.ok or tb.ok:
        out["type"] = "ternary"
        ref = ta if ta.ok else tb
        out["components"] = ref.comps
        side = {}
        for nm, R, T in ((na, A, ta), (nb, B, tb)):
            if T.ok:
                # 每 1% 组成对应多少像素（三角形边长 / 100）
                c0 = T.to_px({T.comps[0]: 100, T.comps[1]: 0, T.comps[2]: 0})
                c1 = T.to_px({T.comps[0]: 0, T.comps[1]: 100, T.comps[2]: 0})
                side[nm] = (T, polys(R, None), math.dist(c0, c1) / 100)
        # 局部放大的三元图（某组分覆盖范围 ≤ 30%）用 2.5% 网格
        rng = []
        for nm, (T, P, ppu) in side.items():
            vs = [T.to_comp(x, y) for _, _, poly in P for x, y in poly]
            if vs:
                rng.append(min(max(v[k] for v in vs) - min(v[k] for v in vs) for k in T.comps))
        if rng and min(rng) <= 30:
            step = 2.5
        out["grid_step"] = step
        for a, b, c in ternary_grid(step):
            comp = dict(zip(ref.comps, (a, b, c)))
            rec = {"comp": comp}
            near = False
            for nm, (T, P, ppu) in side.items():
                # 两个模型的组分名可能写法不同，按位置对应
                cm = dict(zip(T.comps, (a, b, c)))
                ph, raw, d = classify(T.to_px(cm), P, snap=1.5 * ppu) if P else (None, None, math.inf)
                rec["phase_" + nm], rec["raw_" + nm] = ph, raw
                near |= d / ppu < 2.5
            rec["near_boundary"] = near
            out["grid"].append(rec)
        for nm, R, T in ((na, A, ta), (nb, B, tb)):
            if not T.ok:
                continue
            for mk in R.get("marks") or []:
                px = mk.get("px") or [None, None]
                if len(px) == 2 and _f(px[0]) is not None and _f(px[1]) is not None:
                    cm = T.to_comp(float(px[0]), float(px[1]))
                    out["marks"].append({"by": nm, "comp": {k: round(v, 1) for k, v in zip(ref.comps, cm.values())},
                                         "phase": nphase(mk.get("phase")), "phase_raw": mk.get("phase_raw")})
    else:
        xa, ya = Axis(A.get("x_axis")), Axis(A.get("y_axis"))
        xb, yb = Axis(B.get("x_axis")), Axis(B.get("y_axis"))
        X, Y = (xa, ya) if xa.ok and ya.ok else (xb, yb)
        if not (X.ok and Y.ok):
            return out
        out["type"] = "binary"
        out["components"] = {"x": X.title, "x_unit": X.unit, "y": Y.title, "y_unit": Y.unit}
        xs = np.linspace(X.vmin, X.vmax, 21)
        ys = np.linspace(Y.vmin, Y.vmax, 21)
        side = {}
        for nm, R, xx, yy in ((na, A, xa, ya), (nb, B, xb, yb)):
            if xx.ok and yy.ok:
                side[nm] = (xx, yy, polys(R, None))
        for xv in xs:
            for yv in ys:
                rec = {"x": round(float(xv), 4), "y": round(float(yv), 4)}
                near = False
                for nm, (xx, yy, P) in side.items():
                    px = (xx.to_px(float(xv)), yy.to_px(float(yv)))
                    # 2.5% 轴跨度对应的像素
                    tol = 0.025 * min(abs(xx.to_px(X.vmax) - xx.to_px(X.vmin)), abs(yy.to_px(Y.vmax) - yy.to_px(Y.vmin)))
                    ph, raw, d = classify(px, P, snap=0.6 * tol) if P and None not in px else (None, None, math.inf)
                    rec["phase_" + nm], rec["raw_" + nm] = ph, raw
                    near |= d < tol
                rec["near_boundary"] = near
                out["grid"].append(rec)
        for nm, R, xx, yy in ((na, A, xa, ya), (nb, B, xb, yb)):
            if not (xx.ok and yy.ok):
                continue
            for mk in R.get("marks") or []:
                px = mk.get("px") or [None, None]
                if len(px) == 2 and _f(px[0]) is not None and _f(px[1]) is not None:
                    out["marks"].append({"by": nm, "x": round(xx.to_value(float(px[0])), 3),
                                         "y": round(yy.to_value(float(px[1])), 3),
                                         "phase": nphase(mk.get("phase")), "phase_raw": mk.get("phase_raw")})
    out["marks"] = pair_marks(out["marks"], out["type"], na, nb, out.get("components"))
    # 网格点置信度：先比图上的原始标签（几何是否一致），再看两边的标准相态叫法
    def rawkey(r):
        return re.sub(r"[^a-z0-9+]", "", str(r or "").lstrip("~").lower().replace("α", "a"))
    st = {"grid": 0, "both": 0, "conflict": 0, "single": 0, "none": 0}
    lmap = {}
    for r in out["grid"]:
        a, b = r.get("phase_" + na), r.get("phase_" + nb)
        ra, rb = r.get("raw_" + na), r.get("raw_" + nb)
        if (a or ra) and (b or rb):
            same_geom = (ra and rb and rawkey(ra) == rawkey(rb)) or (a and a == b)
            r["conf"] = "both" if same_geom else "conflict"
            if same_geom:
                r["phase"] = a if a == b else (a or b)
                r["raw"] = str(ra or rb).lstrip("~")
                if a != b:
                    r["phase_disagree"] = True
                    lmap[rawkey(ra or rb)] = {"raw": r["raw"], na: a, nb: b}
            else:
                r["phase"] = None
        elif a or ra or b or rb:
            r["conf"] = f"single:{na if (a or ra) else nb}"
            r["phase"] = a or b
            r["raw"] = str(ra or rb or "").lstrip("~") or None
        else:
            r["conf"], r["phase"] = "none", None
        st["grid"] += 1
        st[r["conf"].split(":")[0]] += 1
    out["label_disagree"] = list(lmap.values())
    out["stats"] = st
    return out
