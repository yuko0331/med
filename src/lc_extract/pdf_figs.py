"""从 PDF 里找到指定的图并裁成图片，供扒图用。

用法：python3 -I src/lc_extract/pdf_figs.py <pdf_dir> <want.json> <out_dir> [--dpi 250]
want.json：{"<研究ID>": ["3", "5", ...]}（图号），或 {"<研究ID>": "all"}
做法：
  1. pdfplumber 逐页把文字按行聚起来，找以 "Fig. N" / "Figure N" 开头的行当图注候选
  2. 同一图号有多个候选时（正文里也可能有行首 "Fig. 3 shows…"），取上方紧挨着图形对象（嵌入图片、矢量线条）的那个
  3. 图的范围 = 图注上方、同一栏内、和图注相连的那一簇图形对象的外框（簇内上下间隔 < 40 pt），外扩 8 pt
     图注在图下方是绝大多数期刊的排法；上方找不到图形时再看下方
  4. 用 pdftoppm 按 dpi 渲染该页并裁剪；找不到图形对象时退回"图注上方到上一段正文之间"的整栏区域，标 method=fallback
输出：<out_dir>/<研究ID>_fig<N>.png，以及 <out_dir>/crops.json（页码、外框、方法）
"""
import json, os, re, subprocess, sys, tempfile
import pdfplumber
from PIL import Image

CAP = re.compile(r"^(Fig\.?|Figure|FIG\.?|FIGURE)\s*(S?\d+)\s*[\.:|\-–—]?\s*(.*)$")


def lines_of(page):
    words = page.extract_words(keep_blank_chars=False, use_text_flow=True, extra_attrs=["size"])
    words.sort(key=lambda w: (round(w["top"]), w["x0"]))
    lines = []
    for w in words:
        if lines and abs(lines[-1]["top"] - w["top"]) < 2.5 and w["x0"] >= lines[-1]["x1"] - 1 and \
                w["x0"] - lines[-1]["x1"] < 15:
            L = lines[-1]
            L["text"] += " " + w["text"]
            L["x1"], L["bottom"] = max(L["x1"], w["x1"]), max(L["bottom"], w["bottom"])
        else:
            lines.append({"text": w["text"], "x0": w["x0"], "x1": w["x1"], "top": w["top"], "bottom": w["bottom"],
                          "size": w.get("size", 0)})
    return lines


def graphics(page):
    objs = []
    for im in page.images:
        objs.append((im["x0"], im["top"], im["x1"], im["bottom"], "image"))
    for kind in ("rects", "lines", "curves"):
        for o in getattr(page, kind):
            w, h = o["x1"] - o["x0"], o["bottom"] - o["top"]
            if w > page.width * 0.9 and h < 2:          # 页眉页脚的分隔横线
                continue
            objs.append((o["x0"], o["top"], o["x1"], o["bottom"], kind))
    return objs


def column_of(cap, page):
    mid = page.width / 2
    if cap["x0"] < mid - 20 and cap["x1"] > mid + 20:
        return 0, page.width                              # 跨栏图注
    if cap["x1"] <= mid + 20:
        return 0, mid + 5
    return mid - 5, page.width


def cluster_near(objs, y_edge, above=True, gap=40):
    """取紧挨 y_edge（图注上沿或下沿）的那一簇图形对象。"""
    if above:
        cand = sorted([o for o in objs if o[3] <= y_edge + 4], key=lambda o: -o[3])
    else:
        cand = sorted([o for o in objs if o[1] >= y_edge - 4], key=lambda o: o[1])
    if not cand:
        return None
    first = cand[0]
    if (above and y_edge - first[3] > 60) or (not above and first[1] - y_edge > 60):
        return None
    box = list(first[:4])
    for o in cand[1:]:
        if above and o[3] >= box[1] - gap:
            box = [min(box[0], o[0]), min(box[1], o[1]), max(box[2], o[2]), max(box[3], o[3])]
        elif not above and o[1] <= box[3] + gap:
            box = [min(box[0], o[0]), min(box[1], o[1]), max(box[2], o[2]), max(box[3], o[3])]
    return box


def find_figures(pdf_path, want):
    """图注上方、同一栏内，直到上一个"屏障"（别的图注或正文长行）为止的区域就是这张图：
    区域里的图形对象和文字（刻度、图例、轴标题）合起来取外框。"""
    found = {}
    with pdfplumber.open(pdf_path) as pdf:
        for pno, page in enumerate(pdf.pages, start=1):
            lines = lines_of(page)
            objs = None
            for L in lines:
                m = CAP.match(L["text"])
                if not m:
                    continue
                n = m.group(2).upper()
                if want != "all" and n not in want:
                    continue
                if objs is None:
                    objs = graphics(page)
                x0c, x1c = column_of(L, page)
                colw = x1c - x0c

                def in_col(a0, a1):
                    return a0 >= x0c - 6 and a1 <= x1c + 6

                # 屏障：图注上方同栏里，别的图注，或正文段落里的行（够宽、≥6 个词、上下紧挨着另一行同样的行）
                colw_ref = min(colw, page.width / 2 + 10)

                def prose(l):
                    # 有的 PDF 词间没有空格（整行粘成一个"词"），所以也按字符数判断
                    return (l["x1"] - l["x0"]) > 0.5 * colw_ref and (len(l["text"].split()) >= 6 or len(l["text"]) >= 35)

                def in_paragraph(l):
                    hgt = max(l["bottom"] - l["top"], 6)
                    return any(m is not l and prose(m) and 0 < abs(m["top"] - l["top"]) < 2.2 * hgt
                               and min(m["x1"], l["x1"]) - max(m["x0"], l["x0"]) > 0.3 * colw_ref for m in lines)
                bars = [l["bottom"] for l in lines if l["bottom"] <= L["top"] - 1 and in_col(l["x0"], l["x1"])
                        and (CAP.match(l["text"]) or (prose(l) and in_paragraph(l)))]
                # 长行如果落在图形对象内部（比如宽图例），不算屏障
                def inside_graphics(y):
                    return any(o[1] - 2 <= y <= o[3] + 2 and (o[2] - o[0]) > 0.3 * colw for o in objs)
                bars = [b for b in bars if not inside_graphics(b)]
                y_lim = max(bars) if bars else 25.0
                g = [o for o in objs if in_col(o[0], o[2]) and o[1] >= y_lim - 2 and o[3] <= L["top"] + 4
                     and (o[2] - o[0]) * (o[3] - o[1]) > 2]
                t = [l for l in lines if in_col(l["x0"], l["x1"]) and l["top"] >= y_lim - 1 and l["bottom"] <= L["top"] + 1
                     and not CAP.match(l["text"])]
                method = "region"
                if g:
                    box = [min(o[0] for o in g), min(o[1] for o in g), max(o[2] for o in g), max(o[3] for o in g)]
                    method = "graphics"
                    for l in t:                             # 把区域里的文字并进来
                        box = [min(box[0], l["x0"]), min(box[1], l["top"]), max(box[2], l["x1"]), max(box[3], l["bottom"])]
                elif t:
                    box = [min(l["x0"] for l in t), min(l["top"] for l in t), max(l["x1"] for l in t), max(l["bottom"] for l in t)]
                else:
                    box = [x0c + 4, y_lim, x1c - 4, L["top"] - 2]
                    method = "fallback"
                area = (box[2] - box[0]) * (box[3] - box[1])
                score = area / (page.width * page.height) if method == "graphics" else 0.0
                if (box[3] - box[1]) < 40:                  # 区域太矮，多半是正文里行首的 "Fig. N"
                    continue
                prev = found.get(n)
                if prev is None or score > prev["score"]:
                    found[n] = {"page": pno, "bbox_pt": [round(v, 1) for v in box], "method": method, "score": round(score, 3),
                                "caption": L["text"][:200], "page_size_pt": [page.width, page.height]}
    return found


def render_crop(pdf_path, info, dpi, dst):
    with tempfile.TemporaryDirectory() as td:
        base = os.path.join(td, "p")
        subprocess.run(["pdftoppm", "-r", str(dpi), "-f", str(info["page"]), "-l", str(info["page"]), "-png", pdf_path, base],
                       check=True, capture_output=True)
        png = next(os.path.join(td, f) for f in os.listdir(td) if f.endswith(".png"))
        im = Image.open(png)
        k = dpi / 72.0
        x0, y0, x1, y1 = info["bbox_pt"]
        pad = 8
        box = (max(0, int((x0 - pad) * k)), max(0, int((y0 - pad) * k)), min(im.width, int((x1 + pad) * k)),
               min(im.height, int((y1 + pad) * k)))
        im.crop(box).convert("RGB").save(dst)
        return [box[2] - box[0], box[3] - box[1]]


def main():
    pdf_dir, want_p, out = sys.argv[1:4]
    dpi = int(sys.argv[sys.argv.index("--dpi") + 1]) if "--dpi" in sys.argv else 250
    want = json.load(open(want_p, encoding="utf-8"))
    os.makedirs(out, exist_ok=True)
    files = {re.match(r"\d+_([A-Z0-9]{8})_", f).group(1): f for f in os.listdir(pdf_dir)
             if f.endswith(".pdf") and re.match(r"\d+_([A-Z0-9]{8})_", f)}
    crops_p = os.path.join(out, "crops.json")
    crops = json.load(open(crops_p)) if os.path.exists(crops_p) else {}
    for sid, figs in want.items():
        if sid not in files:
            continue
        pdf = os.path.join(pdf_dir, files[sid])
        wanted = "all" if figs == "all" else {str(x).upper() for x in figs}
        found = find_figures(pdf, wanted)
        for n, info in found.items():
            dst = os.path.join(out, f"{sid}_fig{n}.png")
            info["size_px"] = render_crop(pdf, info, dpi, dst)
            crops[f"{sid}_fig{n}"] = info
        if wanted != "all":
            for n in wanted - set(found):
                crops[f"{sid}_fig{n}"] = {"method": "not_found"}
    json.dump(crops, open(crops_p, "w"), indent=1, ensure_ascii=False)
    import collections
    print(f"{len(crops)} crops; methods: {dict(collections.Counter(v['method'] for v in crops.values()))}")


if __name__ == "__main__":
    main()
