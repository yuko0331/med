"""扒图结果的公共工具：刻度换算、自洽检查、叠加图。

- 坐标轴：线性轴和对数轴用全部刻度做最小二乘，分类轴在刻度之间分段线性插值。
- 三元图：用 ≥3 个标定点（像素 → 组成）解仿射变换，像素多边形可以换算成组成。
- 自洽：模型对每个点同时给了像素位置和读数，用刻度把像素换算成数值，和读数对比。
- 叠加图：把刻度、点（圆圈 = 模型看到的像素位置，叉 = 读数换算回去的位置）和相区画回原图，供人工核对。
"""
import math
import numpy as np
from PIL import Image, ImageDraw, ImageFont

PALETTE = [(228, 26, 28), (55, 126, 184), (77, 175, 74), (152, 78, 163), (255, 127, 0), (166, 86, 40),
           (247, 129, 191), (0, 150, 150), (120, 120, 0), (90, 90, 90)]


def _f(x):
    try:
        if x is None:
            return None
        v = float(x)
        return v if math.isfinite(v) else None
    except (TypeError, ValueError):
        return None


class Axis:
    """px <-> value。scale: linear / log / categorical。"""

    def __init__(self, ax, evidence=None):
        """evidence：数据点的 (像素, 读数) 对。刻度之间互相矛盾（某个刻度读错）时，
        用它们判断去掉哪个刻度：选让数据点像素换算值和读数最吻合的那组刻度。"""
        self.ok = False
        self.dropped_tick = None
        if not ax:
            return
        self.scale = (ax.get("scale") or "linear").lower()
        self.unit = ax.get("unit")
        self.title = ax.get("title")
        pts = [(_f(t.get("px")), _f(t.get("value"))) for t in ax.get("ticks") or []]
        pts = sorted({(p, v) for p, v in pts if p is not None and v is not None})
        if self.scale == "log":
            pts = [(p, math.log10(v)) for p, v in pts if v > 0]
        if len({p for p, _ in pts}) < 2:
            return
        self.pts = pts
        P = np.array([p for p, _ in pts])
        V = np.array([v for _, v in pts])
        if self.scale == "categorical":
            self.P, self.V = P, V
        else:
            a, b = np.polyfit(P, V, 1)
            span = float(V.max() - V.min()) or 1.0
            ev = [(float(p), float(math.log10(v) if self.scale == "log" else v)) for p, v in (evidence or [])
                  if p is not None and v is not None and (self.scale != "log" or v > 0)]
            if len(P) >= 3 and np.max(np.abs(a * P + b - V)) > 0.02 * span and len(ev) >= 3:
                E = np.array(ev)

                def ev_err(a_, b_):
                    return float(np.median(np.abs(a_ * E[:, 0] + b_ - E[:, 1])))
                best = (ev_err(a, b), None, a, b)
                for k in range(len(P)):
                    m = np.ones(len(P), bool)
                    m[k] = False
                    if len(set(P[m])) < 2:
                        continue
                    a2, b2 = np.polyfit(P[m], V[m], 1)
                    if np.max(np.abs(a2 * P[m] + b2 - V[m])) > 0.01 * span:
                        continue
                    e2 = ev_err(a2, b2)
                    if e2 < best[0]:
                        best = (e2, k, a2, b2)
                if best[1] is not None and best[0] <= 0.02 * span:
                    a, b = best[2], best[3]
                    self.dropped_tick = self.pts[best[1]]
                    self.pts = [pt for i, pt in enumerate(self.pts) if i != best[1]]
            self.a, self.b = a, b
            P2 = np.array([p for p, _ in self.pts])
            V2 = np.array([v for _, v in self.pts])
            self.resid = float(np.max(np.abs(a * P2 + b - V2))) if len(P2) > 2 else 0.0
            if len(P2) >= 4 and self.resid > 0.02 * span and np.all(np.diff(V2[np.argsort(P2)]) != 0) and \
                    (np.all(np.diff(V2[np.argsort(P2)]) > 0) or np.all(np.diff(V2[np.argsort(P2)]) < 0)):
                # 刻度间距不均匀但单调（断轴、分段坐标）：在刻度之间分段线性插值
                self.scale = "piecewise"
                self.P, self.V = P2, V2
        self.vmin, self.vmax = float(V.min()), float(V.max())
        self.ok = True

    def _lin(self, x, xs, ys):
        # 分段线性，两端外推
        if x <= xs[0]:
            i = 0
        elif x >= xs[-1]:
            i = len(xs) - 2
        else:
            i = int(np.searchsorted(xs, x) - 1)
        x0, x1, y0, y1 = xs[i], xs[i + 1], ys[i], ys[i + 1]
        return y0 + (y1 - y0) * (x - x0) / (x1 - x0) if x1 != x0 else y0

    def to_value(self, px):
        if px is None:
            return None
        if self.scale in ("categorical", "piecewise"):
            o = np.argsort(self.P)
            v = self._lin(px, self.P[o], self.V[o])
        else:
            v = self.a * px + self.b
        return 10 ** v if self.scale == "log" else float(v)

    def to_px(self, value):
        if value is None:
            return None
        v = math.log10(value) if self.scale == "log" and value > 0 else value
        if self.scale == "log" and value <= 0:
            return None
        if self.scale in ("categorical", "piecewise"):
            o = np.argsort(self.V)
            return float(self._lin(v, self.V[o], self.P[o]))
        return float((v - self.b) / self.a) if self.a else None

    def span(self):
        lo, hi = self.vmin, self.vmax
        return (10 ** hi - 10 ** lo) if self.scale == "log" else (hi - lo)


def axes_of(pan):
    """面板的 x、y 轴，带数据点证据（用于剔除读错的刻度）。"""
    ex, ey = [], []
    for se in pan.get("series") or []:
        for pt in se.get("points") or []:
            px = pt.get("px") or [None, None]
            if isinstance(px, list) and len(px) == 2:
                ex.append((_f(px[0]), _f(pt.get("x"))))
                ey.append((_f(px[1]), _f(pt.get("y"))))
    return Axis(pan.get("x_axis"), ex), Axis(pan.get("y_axis"), ey)


class Ternary:
    """像素 (x, y) <-> 组成 {c1, c2, c3}（和为 100）。用最小二乘仿射：comp = A·[x, y, 1]。"""

    def __init__(self, tern):
        self.ok = False
        if not tern or not tern.get("calib"):
            return
        comps = tern.get("components") or []
        rows, X = [], []
        for c in tern["calib"]:
            px = c.get("px") or [None, None]
            comp = c.get("comp") or {}
            if _f(px[0]) is None or _f(px[1]) is None:
                continue
            if not comps:
                comps = list(comp.keys())
            vals = [_f(comp.get(k)) for k in comps]
            if None in vals or len(vals) != 3:
                continue
            rows.append(vals)
            X.append([float(px[0]), float(px[1]), 1.0])
        if len(rows) < 3:
            return
        X, Y = np.array(X), np.array(rows)
        if np.linalg.matrix_rank(X) < 3:
            return
        self.A, *_ = np.linalg.lstsq(X, Y, rcond=None)      # 3x3
        self.comps = comps
        self.calib_resid = float(np.max(np.abs(X @ self.A - Y)))
        # 反变换：组成的前两个分量 -> 像素
        M = self.A[:2, :2].T                                # 2x2: [c1,c2] = M·[x,y] + t
        self.Minv = np.linalg.inv(M)
        self.t = self.A[2, :2]
        self.ok = True

    def to_comp(self, x, y):
        v = np.array([x, y, 1.0]) @ self.A
        return {k: float(c) for k, c in zip(self.comps, v)}

    def to_px(self, comp):
        c = np.array([_f(comp.get(self.comps[0])) or 0.0, _f(comp.get(self.comps[1])) or 0.0])
        xy = self.Minv @ (c - self.t)
        return float(xy[0]), float(xy[1])


def font(size):
    for p in ("/System/Library/Fonts/Supplemental/Arial.ttf", "/System/Library/Fonts/Helvetica.ttc"):
        try:
            return ImageFont.truetype(p, size)
        except OSError:
            pass
    return ImageFont.load_default()


def overlay(orig_path, result, out_path, title=""):
    """把一个模型的扒图结果画回原图。"""
    im = Image.open(orig_path).convert("RGB")
    w, h = im.size
    s = 2 if max(w, h) < 900 else 1
    im = im.resize((w * s, h * s), Image.LANCZOS)
    pad = 22
    canvas = Image.new("RGB", (w * s, h * s + pad), "white")
    canvas.paste(im, (0, pad))
    base = canvas.convert("RGBA")
    layer = Image.new("RGBA", base.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    f, fs = font(13), font(10)
    d.text((4, 3), title, fill=(0, 0, 0, 255), font=f)

    def P(x, y):
        return (x * s, y * s + pad)

    k = 0
    mark_cols = {}
    for pan in result.get("panels") or []:
        xa, ya = axes_of(pan)
        bb = pan.get("plot_bbox_px") or [None] * 4
        bb = [_f(v) for v in bb] if len(bb) == 4 else [None] * 4
        # 刻度标定：红色小十字
        if xa.ok:
            yb = bb[3] if bb[3] is not None else (ya.to_px(ya.vmin) if ya.ok else h - 5)
            for p, v in xa.pts:
                X, Y = P(p, yb)
                d.line([(X, Y - 6), (X, Y + 6)], fill=(255, 0, 0, 255), width=2)
                d.text((X + 2, Y + 4), f"{10 ** v:g}" if xa.scale == "log" else f"{v:g}", fill=(255, 0, 0, 255), font=fs)
        if ya.ok:
            xl = bb[0] if bb[0] is not None else (xa.to_px(xa.vmin) if xa.ok else 5)
            for p, v in ya.pts:
                X, Y = P(xl, p)
                d.line([(X - 6, Y), (X + 6, Y)], fill=(255, 0, 0, 255), width=2)
                d.text((X - 30, Y - 12), f"{10 ** v:g}" if ya.scale == "log" else f"{v:g}", fill=(255, 0, 0, 255), font=fs)
        for se in pan.get("series") or []:
            col = PALETTE[k % len(PALETTE)]
            k += 1
            first = True
            for pt in se.get("points") or []:
                px = pt.get("px") or [None, None]
                if len(px) == 2 and _f(px[0]) is not None and _f(px[1]) is not None:
                    X, Y = P(float(px[0]), float(px[1]))
                    d.ellipse([X - 5, Y - 5, X + 5, Y + 5], outline=col + (255,), width=2)
                    if first:
                        d.text((X + 6, Y - 14), str(se.get("label") or se.get("legend") or "?")[:24],
                               fill=col + (255,), font=fs)
                        first = False
                if xa.ok and ya.ok:
                    gx, gy = xa.to_px(_f(pt.get("x"))), ya.to_px(_f(pt.get("y")))
                    if gx is not None and gy is not None:
                        X, Y = P(gx, gy)
                        d.line([(X - 4, Y - 4), (X + 4, Y + 4)], fill=col + (255,), width=2)
                        d.line([(X - 4, Y + 4), (X + 4, Y - 4)], fill=col + (255,), width=2)
        tern = Ternary(pan.get("ternary"))
        if tern.ok:
            for c in pan["ternary"]["calib"]:
                px = c.get("px") or [None, None]
                if _f(px[0]) is None:
                    continue
                X, Y = P(float(px[0]), float(px[1]))
                d.line([(X - 7, Y), (X + 7, Y)], fill=(255, 0, 0, 255), width=2)
                d.line([(X, Y - 7), (X, Y + 7)], fill=(255, 0, 0, 255), width=2)
                d.text((X + 4, Y + 2), "/".join(f"{_f(v) or 0:g}" for v in (c.get("comp") or {}).values()),
                       fill=(255, 0, 0, 255), font=fs)
        for j, rg in enumerate(pan.get("regions") or []):
            poly = [(float(a), float(b)) for a, b in (rg.get("polygon_px") or []) if _f(a) is not None and _f(b) is not None]
            if len(poly) < 3:
                continue
            col = PALETTE[j % len(PALETTE)]
            pts = [P(x, y) for x, y in poly]
            d.polygon(pts, fill=col + (60,), outline=col + (255,))
            cx, cy = sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts)
            d.text((cx - 10, cy - 6), str(rg.get("phase") or rg.get("raw"))[:18], fill=col + (255,), font=f)
        for mk in pan.get("marks") or []:
            px = mk.get("px") or [None, None]
            if len(px) == 2 and _f(px[0]) is not None and _f(px[1]) is not None:
                ph = str(mk.get("phase") or mk.get("phase_raw"))
                if ph not in mark_cols:
                    mark_cols[ph] = PALETTE[len(mark_cols) % len(PALETTE)]
                col = mark_cols[ph]
                X, Y = P(float(px[0]), float(px[1]))
                d.ellipse([X - 4, Y - 4, X + 4, Y + 4], outline=col + (255,), width=2)
    x0 = 10 + d.textlength(title, font=f) + 20
    for ph, col in mark_cols.items():
        d.ellipse([x0, 6, x0 + 9, 15], outline=col + (255,), width=2)
        d.text((x0 + 12, 3), ph, fill=col + (255,), font=f)
        x0 += 24 + d.textlength(ph, font=f)
    Image.alpha_composite(base, layer).convert("RGB").save(out_path, quality=85) if out_path.lower().endswith(".jpg") \
        else Image.alpha_composite(base, layer).convert("RGB").save(out_path)


def consistency(result):
    """每个点：像素换算值 vs 模型读数，返回 (最大 y 偏差占轴跨度比例, 点数, 坏点数)。"""
    worst, n, bad = 0.0, 0, 0
    for pan in result.get("panels") or []:
        xa, ya = axes_of(pan)
        if not (xa.ok and ya.ok):
            continue
        span = ya.span() or 1.0
        for se in pan.get("series") or []:
            for pt in se.get("points") or []:
                px = pt.get("px") or [None, None]
                y = _f(pt.get("y"))
                if y is None or len(px) != 2 or _f(px[1]) is None:
                    continue
                dy = abs(ya.to_value(float(px[1])) - y) / span
                n += 1
                bad += dy > 0.03
                worst = max(worst, dy)
    return worst, n, bad
