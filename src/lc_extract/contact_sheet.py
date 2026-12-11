"""把一批裁好的图拼成缩略图总览，快速检查裁剪有没有切掉坐标轴、带进别的图。

用法：python3 -I src/lc_extract/contact_sheet.py <img_dir> <out_prefix> [--per 30] [--cols 6] [--thumb 300]
输出：<out_prefix>_1.png、<out_prefix>_2.png …，每张缩略图下面标文件名。
"""
import os, sys
from PIL import Image, ImageDraw, ImageFont


def main():
    src, out = sys.argv[1:3]
    arg = lambda k, d: int(sys.argv[sys.argv.index(k) + 1]) if k in sys.argv else d
    per, cols, th = arg("--per", 30), arg("--cols", 6), arg("--thumb", 300)
    files = sorted(f for f in os.listdir(src) if f.lower().endswith(".png"))
    try:
        font = ImageFont.truetype("/System/Library/Fonts/Supplemental/Arial.ttf", 13)
    except OSError:
        font = ImageFont.load_default()
    for s in range(0, len(files), per):
        batch = files[s:s + per]
        rows = (len(batch) + cols - 1) // cols
        sheet = Image.new("RGB", (cols * (th + 10), rows * (th + 28)), "white")
        d = ImageDraw.Draw(sheet)
        for i, f in enumerate(batch):
            im = Image.open(os.path.join(src, f)).convert("RGB")
            im.thumbnail((th, th))
            x, y = (i % cols) * (th + 10), (i // cols) * (th + 28)
            sheet.paste(im, (x + (th - im.width) // 2, y))
            d.rectangle([x, y, x + th, y + th], outline=(200, 200, 200))
            d.text((x + 2, y + th + 4), f[:-4], fill=(0, 0, 0), font=font)
        p = f"{out}_{s // per + 1}.png"
        sheet.save(p)
        print(p, sheet.size, len(batch))


if __name__ == "__main__":
    main()
