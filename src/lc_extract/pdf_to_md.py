"""把 PDF 全文转成给提取模型读的文本（.md），格式尽量接近 PMC 那批。

用法：python3 -I src/lc_extract/pdf_to_md.py <pdf_dir> <studies.csv> <out_dir> [--skip id1,id2]
文件名形如 "64_ISNENPG7_标题.pdf"，第二段是研究 ID（交接包的 Zotero 键），输出 <out_dir>/<研究ID>.md。
内容：
  1. 开头一行标明 PMID / DOI / 研究 ID / 题名（来自 studies.csv）
  2. 正文：pdftotext 阅读顺序模式（双栏按栏输出），去掉参考文献
  3. 表格页：含 "Table N" 题注的页再附一份 -layout 版（表格行是对齐的，但右侧可能夹着另一栏的正文）
"""
import csv, os, re, subprocess, sys


def pdftext(pdf, layout=False, first=None, last=None):
    cmd = ["pdftotext", "-enc", "UTF-8"]
    if layout:
        cmd.append("-layout")
    if first:
        cmd += ["-f", str(first), "-l", str(last or first)]
    cmd += [pdf, "-"]
    return subprocess.run(cmd, capture_output=True, text=True, errors="replace").stdout


def strip_refs(txt):
    """去掉参考文献：最后一个独立成行的 References / REFERENCES / Literature cited，且在全文后 40% 里。"""
    ms = list(re.finditer(r"(?m)^\s*(References|REFERENCES|Literature [Cc]ited|Bibliography)\s*$", txt))
    if ms and ms[-1].start() > 0.6 * len(txt):
        return txt[:ms[-1].start()] + "\n[References omitted]\n"
    return txt


def main():
    pdf_dir, studies_p, out = sys.argv[1:4]
    skip = set()
    if "--skip" in sys.argv:
        skip = set(sys.argv[sys.argv.index("--skip") + 1].split(","))
    os.makedirs(out, exist_ok=True)
    meta = {r["study_id"]: r for r in csv.DictReader(open(studies_p, encoding="utf-8-sig"))}
    n, ids = 0, []
    for f in sorted(os.listdir(pdf_dir)):
        m = re.match(r"\d+_([A-Z0-9]{8})_", f)
        if not f.endswith(".pdf") or not m or m.group(1) in skip:
            continue
        sid = m.group(1)
        pdf = os.path.join(pdf_dir, f)
        info = subprocess.run(["pdfinfo", pdf], capture_output=True, text=True).stdout
        pages = int(re.search(r"Pages:\s+(\d+)", info).group(1))
        body = strip_refs(pdftext(pdf))
        table_pages = []
        for pg in range(1, pages + 1):
            t = pdftext(pdf, first=pg)
            if re.search(r"(?m)^\s*(Table|TABLE)\s+[0-9IVX]+", t):
                table_pages.append(pg)
        mt = meta.get(sid, {})
        parts = [f"# {mt.get('title') or f[13:-4]}",
                 f"PMID: {mt.get('pmid') or 'unknown'} | DOI: {mt.get('doi') or 'unknown'} | study_id (handoff): {sid}",
                 "Source: publisher PDF converted to text (pdftotext). Figures are not included; figure captions are in the text.",
                 "", "## ARTICLE TEXT (reading order; tables may appear as one cell per line)", "", body.strip()]
        if table_pages:
            parts += ["", "## TABLE PAGES (layout-preserved copy of the pages that contain tables; table rows are aligned, "
                          "but text from the neighbouring column may appear on the right of the same line)", ""]
            for pg in table_pages:
                parts += [f"[PAGE {pg}]", pdftext(pdf, layout=True, first=pg).rstrip(), ""]
        open(os.path.join(out, f"{sid}.md"), "w", encoding="utf-8").write("\n".join(parts) + "\n")
        ids.append(sid)
        n += 1
    open(os.path.join(out, "ids.txt"), "w").write("\n".join(ids) + "\n")
    print(f"wrote {n} files to {out}")


if __name__ == "__main__":
    main()
