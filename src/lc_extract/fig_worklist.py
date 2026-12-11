"""列出要扒的图：释放曲线和相图，一张图一个任务。

用法：python3 -I src/lc_extract/fig_worklist.py <adjudicated.json> <pmc_xml_dir> <out_tasks.json>
      PDF 批次：先 --want-out want.json 只列出要哪些图（给 pdf_figs.py 裁图），
                裁完再用 --crops crops.json 代替 XML 目录生成任务
来源：
  - 释放：每个释放实验的 "figure" 字段（如 "Fig 4A"）
  - 相图：phase_diagrams 的 "src" 字段里提到的图
  - 补充：digitize 清单里写着释放 / 相图、但上面两类没覆盖到的图
图号按 JATS XML 里 <fig> 的 <label> 对上；补充材料里的图（Fig S1 等）不在正文 XML 里，单独记为 missing。
"""
import json, re, sys, html, collections

REL_KW = re.compile(r"releas|dissolution|cumulative|permeat|diffus", re.I)
PH_KW = re.compile(r"phase diagram|ternary|pseudo-?ternary|pseudoternary|phase behaviou?r|phase map|T[–-]C diagram|"
                   r"temperature (?:vs\.?|versus) |composition (?:vs\.?|versus) temperature|phase boundar", re.I)
FIGREF = re.compile(r"\b(?:Fig(?:ure)?s?\.?|Figures?)\s*(S?\d+)\s*(?:\(?([A-Za-z](?:\s*[-–,&and]+\s*[A-Za-z])*)\)?)?(?![\w])", re.I)


def strip_tags(s):
    return html.unescape(re.sub(r"<[^>]+>", " ", s or "")).replace(" ", " ").strip()


def fig_num(label):
    m = re.search(r"(S?\d+)", label or "", re.I)
    return m.group(1).upper() if m else None


def parse_figs(xml):
    out = {}
    for m in re.finditer(r"<fig(?=[\s>])[^>]*>(.*?)</fig>", xml, flags=re.S):
        body = m.group(1)
        lab = re.search(r"<label>(.*?)</label>", body, flags=re.S)
        label = strip_tags(lab.group(1)) if lab else ""
        if re.match(r"\s*(scheme|chart|table)", label, re.I):
            continue
        cap = re.search(r"<caption>(.*?)</caption>", body, flags=re.S)
        hrefs = re.findall(r"<graphic\b[^>]*xlink:href=\"([^\"]+)\"", body)
        n = fig_num(label)
        if n and hrefs and n not in out:
            out[n] = {"label": label, "caption": re.sub(r"\s+", " ", strip_tags(cap.group(1)) if cap else ""),
                      "graphics": hrefs}
    return out


def refs(text):
    """'Fig 4A (VDAP); Fig S2' -> [('4','A'), ('S2','')]
    也处理列表和范围：'Figs 5a–b, 6a–b, 8a–b' -> 5/6/8；'Figs 1–3' -> 1/2/3；'Figures 2 and 4' -> 2/4"""
    out = []
    t = str(text or "")
    for m in re.finditer(r"\b(?:Fig(?:ure)?s?\.?|Figures?)\s*((?:S?\d+[A-Za-z]?(?:\s*[-–—]\s*[A-Za-z])?\)?"
                         r"(?:\s*(?:,|and|&|[-–—])\s*)?)+)", t, flags=re.I):
        chunk = m.group(1)
        prev = None
        for mm in re.finditer(r"([-–—]\s*)?(S?)(\d+)\s*(\(?[A-Za-z](?:\s*[-–,&]\s*[A-Za-z])*\)?)?(?![\w])", chunk):
            n = int(mm.group(3))
            sup = mm.group(2).upper()
            panel = re.sub(r"[\s()]", "", mm.group(4) or "")
            if panel.lower() == "and":
                panel = ""
            if mm.group(1) and prev is not None and prev[0] == sup and n > prev[1] and n - prev[1] <= 10:
                for k in range(prev[1] + 1, n):                 # 图号范围 1–3
                    out.append((f"{sup}{k}", ""))
            out.append((f"{sup}{n}", panel))
            prev = (sup, n)
    return out


def panel_letters(panel):
    """'A–I' -> {A..I}；'a,b' -> {A,B}；'A and C' -> {A,C}"""
    p = re.sub(r"(?i)\band\b", ",", panel or "")
    out = set()
    for a, b in re.findall(r"([A-Za-z])\s*[-–—]\s*([A-Za-z])", p):
        a, b = a.upper(), b.upper()
        if a <= b:
            out |= {chr(c) for c in range(ord(a), ord(b) + 1)}
    out |= {c.upper() for c in re.findall(r"[A-Za-z]", p)}
    return out


def main():
    src, xml_dir, dst = sys.argv[1:4]
    crops = json.load(open(sys.argv[sys.argv.index("--crops") + 1])) if "--crops" in sys.argv else None
    want_out = sys.argv[sys.argv.index("--want-out") + 1] if "--want-out" in sys.argv else None
    d = json.load(open(src, encoding="utf-8"))
    if want_out:
        want = {}
        for p in d["papers"]:
            ns = set()
            for t in p.get("release", []):
                ns |= {n for n, _ in refs(t.get("figure"))}
            for x in p.get("phase_diagrams", []):
                ns |= {n for n, _ in refs(x.get("src"))}
            for item in p.get("digitize", []):
                if REL_KW.search(item) or PH_KW.search(item):
                    ns |= {n for n, _ in refs(item)[:1]}
            ns = {n for n in ns if not n.startswith("S")}          # 补充材料里的图不在正文 PDF 里
            if ns:
                want[p["pmid"]] = sorted(ns, key=lambda x: int(re.sub(r"\D", "", x) or 0))
        json.dump(want, open(want_out, "w"), indent=1)
        print(f"wanted figures: {sum(len(v) for v in want.values())} in {len(want)} papers -> {want_out}")
        return
    tasks = collections.OrderedDict()
    missing = []
    for p in d["papers"]:
        pmid, pmcid = p["pmid"], p.get("pmcid")
        if crops is not None:
            figs = {k.split("_fig")[1]: {"label": f"Fig. {k.split('_fig')[1]}", "caption": v.get("caption") or "",
                                         "graphics": [f"{k}.png"]}
                    for k, v in crops.items() if k.split("_fig")[0] == pmid and v.get("method") not in (None, "not_found")}
        else:
            try:
                figs = parse_figs(open(f"{xml_dir}/{pmid}.xml", encoding="utf-8").read())
            except FileNotFoundError:
                figs = {}

        def task(n):
            key = f"{pmid}_fig{n}"
            if key not in tasks:
                f = figs[n]
                tasks[key] = {"task_id": key, "pmid": pmid, "pmcid": pmcid, "fig": n, "label": f["label"],
                              "caption": f["caption"], "graphics": f["graphics"], "release": [], "phase": [],
                              "extra": []}
            return tasks[key]

        for t in p.get("release", []):
            for n, panel in refs(t.get("figure")):
                if n not in figs:
                    missing.append([pmid, pmcid, f"Fig {n}{panel}", "release", t.get("test") or ""])
                    continue
                pts = [q for q in t.get("points", [])]
                task(n)["release"].append({
                    "panel": panel, "test": t.get("test"), "labels": t.get("labels") or [],
                    "apparatus": t.get("apparatus"), "medium": t.get("medium"), "sampling_raw": t.get("sampling_raw"),
                    "duration_raw": t.get("duration_raw"), "figure_field": t.get("figure"),
                    "n_text_points": len(pts)})
        for x in p.get("phase_diagrams", []):
            for n, panel in refs(x.get("src")):
                if n not in figs:
                    missing.append([pmid, pmcid, f"Fig {n}{panel}", "phase", x.get("what") or ""])
                    continue
                task(n)["phase"].append({"panel": panel, "what": x.get("what"), "src": x.get("src")})
        for item in p.get("digitize", []):
            kind = "release" if REL_KW.search(item) else "phase" if PH_KW.search(item) else None
            if not kind:
                continue
            for n, panel in refs(item)[:1]:
                if n not in figs:
                    missing.append([pmid, pmcid, f"Fig {n}{panel}", kind, item])
                    continue
                key = f"{pmid}_fig{n}"
                if key in tasks and tasks[key][kind]:
                    continue
                task(n)["extra"].append({"kind": kind, "panel": panel, "item": item})
    for t in tasks.values():
        kinds = [k for k in ("release", "phase") if t[k]] + sorted({e["kind"] for e in t["extra"]})
        t["kinds"] = sorted(set(kinds))
    # 去掉重复的 missing
    seen, miss = set(), []
    for m in missing:
        k = tuple(m[:4])
        if k not in seen:
            seen.add(k)
            miss.append(m)
    json.dump({"tasks": list(tasks.values()), "missing": miss}, open(dst, "w", encoding="utf-8"),
              ensure_ascii=False, indent=1)
    c = collections.Counter("+".join(t["kinds"]) for t in tasks.values())
    print(f"{len(tasks)} figure tasks from {len({t['pmid'] for t in tasks.values()})} papers: {dict(c)}")
    print(f"missing (not in main-text XML): {len(miss)}", collections.Counter(m[3] for m in miss))


if __name__ == "__main__":
    main()
