"""按 PMCID 从 PMC 取 JATS XML，转成带表格的 Markdown，供 AI 提取用。

用法：python3 -I src/lc_extract/fetch_pmc.py <ids.tsv> <xml_dir> <md_dir>
  ids.tsv：每行 "pmid<TAB>pmcid"
输出：<xml_dir>/<pmid>.xml（原始 JATS）与 <md_dir>/<pmid>.md（标题、摘要、正文、表格 TSV、图注）。
参考文献不转（省 token）。出版商不允许 XML 全文时，md 里只有摘要，并在 stdout 标出。
全文只存在 data/fulltext/（已 gitignore），不随仓库公开。
"""
import os, sys, time, urllib.request, urllib.parse
import xml.etree.ElementTree as ET

EU = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi"


def txt(el):
    return " ".join("".join(el.itertext()).split()) if el is not None else ""


def table_md(tw):
    out = []
    label, cap = txt(tw.find("label")), txt(tw.find("caption"))
    out.append(f"\n[TABLE] {label} {cap}".rstrip())
    for tr in tw.iter("tr"):
        cells = [txt(c) for c in tr if c.tag in ("td", "th")]
        if cells:
            out.append("\t".join(cells))
    foot = txt(tw.find("table-wrap-foot"))
    if foot:
        out.append(f"[TABLE NOTE] {foot}")
    return "\n".join(out) + "\n"


def sec_md(sec, level):
    parts = []
    title = txt(sec.find("title"))
    if title:
        parts.append("\n" + "#" * min(level, 6) + " " + title)
    for ch in sec:
        if ch.tag == "p":
            parts.append(txt(ch))
            # 段落里内嵌的表 / 图
            for tw in ch.iter("table-wrap"):
                parts.append(table_md(tw))
            for fig in ch.iter("fig"):
                parts.append(f"[FIGURE] {txt(fig.find('label'))} {txt(fig.find('caption'))}")
        elif ch.tag == "sec":
            parts.append(sec_md(ch, level + 1))
        elif ch.tag == "table-wrap":
            parts.append(table_md(ch))
        elif ch.tag == "fig":
            parts.append(f"[FIGURE] {txt(ch.find('label'))} {txt(ch.find('caption'))}")
        elif ch.tag in ("list", "disp-formula", "boxed-text", "statement"):
            parts.append(txt(ch))
    return "\n".join(p for p in parts if p)


def convert(xml_bytes, pmid, pmcid):
    root = ET.fromstring(xml_bytes)
    art = root.find(".//article")
    if art is None:
        return None, "no_article"
    meta = art.find("front/article-meta")
    title = txt(meta.find("title-group/article-title")) if meta is not None else ""
    abstract = " ".join(txt(a) for a in meta.findall("abstract")) if meta is not None else ""
    body = art.find("body")
    lines = [f"# {title}", f"PMID: {pmid}  PMCID: {pmcid}", "", "## Abstract", abstract]
    status = "ok"
    if body is None or not list(body):
        status = "abstract_only"
    else:
        for ch in body:
            if ch.tag == "sec":
                lines.append(sec_md(ch, 2))
            elif ch.tag == "p":
                lines.append(txt(ch))
            elif ch.tag == "table-wrap":
                lines.append(table_md(ch))
            elif ch.tag == "fig":
                lines.append(f"[FIGURE] {txt(ch.find('label'))} {txt(ch.find('caption'))}")
    # 浮动的表 / 图 / 附件（有些期刊放在 floats-group）
    fg = art.find("floats-group")
    if fg is not None:
        for ch in fg:
            if ch.tag == "table-wrap":
                lines.append(table_md(ch))
            elif ch.tag == "fig":
                lines.append(f"[FIGURE] {txt(ch.find('label'))} {txt(ch.find('caption'))}")
    for sm in art.iter("supplementary-material"):
        lines.append(f"[SUPPLEMENT] {txt(sm.find('label'))} {txt(sm.find('caption'))}")
    return "\n".join(lines), status


def main():
    ids_path, xml_dir, md_dir = sys.argv[1:4]
    os.makedirs(xml_dir, exist_ok=True)
    os.makedirs(md_dir, exist_ok=True)
    pairs = [l.rstrip("\n").split("\t") for l in open(ids_path) if l.strip()]
    for pmid, pmcid in pairs:
        xml_path = os.path.join(xml_dir, f"{pmid}.xml")
        if not os.path.exists(xml_path):
            q = urllib.parse.urlencode({"db": "pmc", "id": pmcid, "retmode": "xml", "tool": "litsearch"})
            for attempt in range(4):
                try:
                    with urllib.request.urlopen(f"{EU}?{q}", timeout=90) as r:
                        data = r.read()
                    break
                except Exception:
                    time.sleep(2 + 3 * attempt)
            else:
                print(f"{pmid}\t{pmcid}\tfetch_failed")
                continue
            open(xml_path, "wb").write(data)
            time.sleep(0.4)
        md, status = convert(open(xml_path, "rb").read(), pmid, pmcid)
        if md is None:
            print(f"{pmid}\t{pmcid}\t{status}")
            continue
        open(os.path.join(md_dir, f"{pmid}.md"), "w", encoding="utf-8").write(md)
        print(f"{pmid}\t{pmcid}\t{status}\t{len(md)}")


if __name__ == "__main__":
    main()
