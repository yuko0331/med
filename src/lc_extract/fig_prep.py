"""给每个扒图任务准备两张图：原图（统一转 PNG）和叠了像素网格的读数图。

用法：python3 -I src/lc_extract/fig_prep.py <tasks.json> <fig_dir> <out_dir>
网格线按原图像素标注（x 向右、y 向下、原点在左上角），模型读出的像素坐标都以原图为准；
小图放大 2 倍再画网格，只是为了看清，标注仍是原图坐标。
"""
import json, os, sys
from PIL import Image, ImageDraw, ImageFont


def font(size):
    for p in ("/System/Library/Fonts/Supplemental/Arial.ttf", "/System/Library/Fonts/Helvetica.ttc",
              "/Library/Fonts/Arial.ttf"):
        if os.path.exists(p):
            return ImageFont.truetype(p, size)
    return ImageFont.load_default()


def step_for(n):
    for s in (50, 100, 200):
        if n / s <= 17:
            return s
    return 500


def dotted(draw, xy0, xy1, fill, width=1, on=3, off=3):
    (x0, y0), (x1, y1) = xy0, xy1
    length = max(abs(x1 - x0), abs(y1 - y0))
    if length == 0:
        return
    t = 0
    while t < length:
        a, b = t / length, min(t + on, length) / length
        draw.line([(x0 + (x1 - x0) * a, y0 + (y1 - y0) * a), (x0 + (x1 - x0) * b, y0 + (y1 - y0) * b)],
                  fill=fill, width=width)
        t += on + off


def grid_image(im):
    w, h = im.size
    s = 2 if max(w, h) < 900 else 1
    step = step_for(max(w, h))
    mx, my = 46, 26  # 左、上留白放坐标标注
    big = im.convert("RGB").resize((w * s, h * s), Image.LANCZOS)
    canvas = Image.new("RGB", (w * s + mx + 8, h * s + my + 16), "white")
    canvas.paste(big, (mx, my))
    over = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(over)
    f = font(12)
    minor = step // 5
    for i in range(0, w // minor + 1):
        x = i * minor
        X = mx + x * s
        major = x % step == 0
        dotted(d, (X, my), (X, my + h * s), (0, 150, 255, 170 if major else 55), on=4 if major else 2, off=3)
        if major:
            d.text((X - 10, 4), str(x), fill=(0, 90, 200, 255), font=f)
            d.text((X - 10, my + h * s + 1), str(x), fill=(0, 90, 200, 255), font=font(9))
    for i in range(0, h // minor + 1):
        y = i * minor
        Y = my + y * s
        major = y % step == 0
        dotted(d, (mx, Y), (mx + w * s, Y), (0, 150, 255, 170 if major else 55), on=4 if major else 2, off=3)
        if major:
            d.text((2, Y - 7), str(y), fill=(0, 90, 200, 255), font=f)
    return Image.alpha_composite(canvas.convert("RGBA"), over).convert("RGB"), {"scale": s, "step": step,
                                                                               "minor": step // 5, "margin": [mx, my]}


def main():
    tasks_p, fig_dir, out_dir = sys.argv[1:4]
    tasks = json.load(open(tasks_p, encoding="utf-8"))["tasks"]
    n = 0
    meta = {}
    for t in tasks:
        g = t["graphics"][0]
        folder = os.path.join(fig_dir, t["pmid"])
        if not os.path.isdir(folder) and os.path.isfile(os.path.join(fig_dir, g)):
            folder = fig_dir                                  # PDF 裁出的图都放在同一个文件夹
        cands = [f for f in os.listdir(folder)] if os.path.isdir(folder) else []
        stem = os.path.splitext(g)[0]
        hit = next((f for f in cands if f == g or os.path.splitext(f)[0] == stem), None)
        if not hit:
            meta[t["task_id"]] = {"status": "no_image"}
            continue
        im = Image.open(os.path.join(folder, hit))
        od = os.path.join(out_dir, t["task_id"])
        os.makedirs(od, exist_ok=True)
        im.convert("RGB").save(os.path.join(od, "original.png"))
        gi, info = grid_image(im)
        gi.save(os.path.join(od, "grid.png"))
        meta[t["task_id"]] = {"status": "ok", "source": hit, "size": list(im.size), **info}
        n += 1
    json.dump(meta, open(os.path.join(out_dir, "prep_meta.json"), "w"), indent=1)
    print(f"prepared {n}/{len(tasks)} tasks -> {out_dir}")


if __name__ == "__main__":
    main()
