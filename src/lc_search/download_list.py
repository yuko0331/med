"""生成"还要下载的全文"清单：去掉交接包里已有全文的，按出版社和优先级分组，输出 CSV、按出版社的 DOI 文本和勾选页。

用法：python3 -I src/lc_search/download_list.py
输入（都在仓库里）：
  data/raw/search/paywalled_for_library.csv     释放检索纳入、PMC 没全文的 255 篇（含 OA 检查结果）
  data/raw/search/handoff_overlap.csv           交接包 158 条和我们的比对（has_pdf = 交接包里有全文）
  data/raw/search/lc_all_routes_records.csv     释放检索记录（取 PMC 只有摘要那几篇的 DOI）
  data/raw/search/phase/phase_records_screened.csv  相图检索记录
  data/fulltext/pmc_ids.tsv / phase_pmc_ids.tsv + 两批的全文 ID 清单   判断哪些 PMC 文献只有摘要
输出：
  data/raw/search/download_list_2026-11-27.csv
  data/raw/search/download_dois/<出版社>.txt    一行一个 DOI，可直接粘进 Zotero 的"通过标识符添加"
  data/raw/search/download_checklist_2026-11-27.html
  data/raw/search/download_phase_optional.csv   相图检索 Y 类、没有全文的（可选，量大）
"""
import csv, html, json, os, re, collections

S = "data/raw/search"
PUB = [("10.1016/", "Elsevier"), ("10.1021/", "ACS"), ("10.1007/", "Springer"), ("10.1208/", "Springer"),
       ("10.1039/", "RSC"), ("10.1080/", "Taylor & Francis"), ("10.3109/", "Taylor & Francis"),
       ("10.1081/", "Taylor & Francis"), ("10.1002/", "Wiley"), ("10.1111/", "Wiley"), ("10.1211/", "Oxford (J Pharm Pharmacol)"),
       ("10.1093/", "Oxford"), ("10.1166/", "American Scientific Publishers"), ("10.1248/", "J-STAGE"),
       ("10.5650/", "J-STAGE"), ("10.2174/", "Bentham"), ("10.3390/", "MDPI"), ("10.2147/", "Dove"),
       ("10.4103/", "Wolters Kluwer Medknow"), ("10.1097/", "Wolters Kluwer"), ("10.1371/", "PLOS"),
       ("10.1155/", "Hindawi"), ("10.1089/", "Mary Ann Liebert"), ("10.1142/", "World Scientific"), ("10.1063/", "AIP"),
       ("10.1088/", "IOP"), ("10.1515/", "De Gruyter"), ("10.4155/", "Future Science"), ("10.2217/", "Future Medicine"),
       ("10.1177/", "SAGE"), ("10.3762/", "Beilstein"), ("10.1038/", "Nature"), ("10.1126/", "Science"),
       ("10.1073/", "PNAS"), ("10.1186/", "BMC (Springer)"), ("10.32592/", "Iranian journal (nkums)"),
       ("10.21065/", "Other"), ("10.1209/", "EDP / IOP"), ("10.1103/", "APS"), ("10.1246/", "Chem Soc Japan"),
       ("10.1271/", "J-STAGE"), ("10.3389/", "Frontiers"), ("10.1172/", "JCI"), ("10.4172/", "OMICS"),
       ("10.1023/", "Springer"), ("10.1691/", "Govi-Verlag (Pharmazie)"), ("10.4274/", "Galenos (Turk J Pharm Sci)"),
       ("10.4149/", "Bratisl Lek Listy"), ("10.3791/", "JoVE")]


def nd(x):
    x = (x or "").strip().lower()
    return re.sub(r"^https?://(dx\.)?doi\.org/", "", x)


def publisher(doi, hint=""):
    for p, name in PUB:
        if doi.startswith(p):
            return name
    if hint and not hint.startswith("10.") and hint != "no DOI":
        return hint.split(" (")[0]
    return "无 DOI（按题名找）" if not doi else f"其他（{doi.split('/')[0]}）"


def main():
    have, have_t = {}, {}
    nt = lambda t: re.sub(r"[^a-z0-9]", "", (t or "").lower())[:50]
    for r in csv.DictReader(open(f"{S}/handoff_overlap.csv", encoding="utf-8-sig")):
        if r["has_pdf"] == "True":
            if r["doi"]:
                have[nd(r["doi"])] = r["study_id"]
            have_t[nt(r["title"])] = r["study_id"]

    def in_handoff(d, title):
        return (d and d in have) or nt(title) in have_t
    out, seen = [], set()

    def add(row):
        d = row["doi"]
        key = d or row.get("title", "")[:60]
        if key in seen:
            return
        seen.add(key)
        out.append(row)

    # 1) 释放检索的 255 篇
    covered = []
    for r in csv.DictReader(open(f"{S}/paywalled_for_library.csv", encoding="utf-8-sig")):
        d = nd(r["doi"])
        base = {"pmid": r["pmid"], "doi": d, "year": r["year"], "journal": r["journal"], "title": r["title"],
                "routes": r["routes"], "oa_status": r["oa_status"], "oa_pdf": r["oa_pdf"],
                "publisher": publisher(d, r["publisher"])}
        if in_handoff(d, r["title"]):
            covered.append({**base, "handoff_study_id": have.get(d) or have_t.get(nt(r["title"]))})
            continue
        if r["oa_pdf"]:
            add({**base, "group": "2 免费可下（开放获取）", "priority": r["priority"], "why": "释放检索纳入；有开放获取 PDF 链接"})
        else:
            add({**base, "group": "1 需图书馆下载", "priority": r["priority"], "why": "释放检索纳入；PMC 没全文"})

    # 2) PMC 只有摘要的（出版社不给 XML 全文）
    recs = {r["pmid"]: r for r in csv.DictReader(open(f"{S}/lc_all_routes_records.csv", encoding="utf-8-sig"))}
    ph = {r["pmid"]: r for r in csv.DictReader(open(f"{S}/phase/phase_records_screened.csv", encoding="utf-8-sig"))}
    full = {l.strip() for l in open("data/raw/extraction/lc_v1/ids_fulltext.txt") if l.strip()}
    full |= {l.strip() for l in open("data/raw/extraction/lc_v1_phase/ids_all.txt") if l.strip()}
    for f, batch in (("data/fulltext/pmc_ids.tsv", "释放"), ("data/fulltext/phase_pmc_ids.tsv", "相图")):
        for line in open(f):
            pmid, pmcid = line.rstrip("\n").split("\t")[:2]
            if pmid in full:
                continue
            r = recs.get(pmid) or ph.get(pmid) or {}
            d = nd(r.get("doi"))
            if in_handoff(d, r.get("title")):
                continue
            add({"pmid": pmid, "doi": d, "year": r.get("year"), "journal": r.get("journal"), "title": r.get("title"),
                 "routes": r.get("routes"), "oa_status": f"PMC {pmcid}（只有摘要）", "oa_pdf": "",
                 "publisher": publisher(d), "group": "3 PMC 只有摘要", "priority": "2" if batch == "释放" else "3",
                 "why": f"{batch}检索纳入；PMC 里出版社只放摘要，要 PDF"})

    # 3) 交接包原白名单里、全文丢在回收站的 6 篇
    items = json.load(open("data/fulltext/handoff_2026-11-27/LLC项目交接包_2026-11-27/02_论文清单/全部历史条目158条.json",
                           encoding="utf-8"))
    for it in items:
        if it["historical_status"] == "原白名单中回收站6条":
            d = nd(it["doi"])
            add({"pmid": "", "doi": d, "year": "", "journal": "", "title": it["title"], "routes": "injectable (handoff)",
                 "oa_status": "", "oa_pdf": "", "publisher": publisher(d), "group": "4 交接包白名单缺全文",
                 "priority": "1", "why": "交接包原下载白名单（注射型），全文在 Zotero 回收站丢失"})

    # 4) PMC 作者手稿缺图（扒图要用；31942262 已判定不是液晶，不列）
    for pmid in ("23882463", "25758637", "29290736", "30462135"):
        r = recs.get(pmid) or ph.get(pmid) or {}
        d = nd(r.get("doi"))
        add({"pmid": pmid, "doi": d, "year": r.get("year"), "journal": r.get("journal"), "title": r.get("title"),
             "routes": r.get("routes"), "oa_status": "PMC 作者手稿（无图）", "oa_pdf": "", "publisher": publisher(d),
             "group": "5 PMC 作者手稿缺图（可选）", "priority": "4", "why": "正文已提取，但图（相图）只在出版社版本里"})

    out.sort(key=lambda r: (r["group"], r["publisher"], r["priority"], -(int(r["year"]) if str(r["year"]).isdigit() else 0)))
    keys = ["group", "priority", "publisher", "doi", "year", "journal", "title", "pmid", "routes", "oa_status", "oa_pdf", "why"]
    with open(f"{S}/download_list_2026-11-27.csv", "w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, keys)
        w.writeheader()
        for r in out:
            w.writerow({k: r.get(k) for k in keys})

    # 按出版社的 DOI 文本（只放需要动手下的：组 1、3、4、5；免费的另放一个文件）
    dd = f"{S}/download_dois"
    os.makedirs(dd, exist_ok=True)
    for f in os.listdir(dd):
        os.remove(os.path.join(dd, f))
    byp = collections.defaultdict(list)
    for r in out:
        if r["doi"] and not r["group"].startswith("2"):
            byp[r["publisher"]].append(r)
    for p, rows in byp.items():
        fn = re.sub(r"[^\w一-鿿&()-]+", "_", p).strip("_")
        rows.sort(key=lambda r: (r["priority"], r["group"]))
        open(os.path.join(dd, f"{fn}.txt"), "w").write("\n".join(r["doi"] for r in rows) + "\n")
    free = [r for r in out if r["group"].startswith("2")]
    open(os.path.join(dd, "_免费开放获取.txt"), "w").write("\n".join(f"{r['doi']}\t{r['oa_pdf']}" for r in free) + "\n")
    nodoi = [r for r in out if not r["doi"]]
    if nodoi:
        open(os.path.join(dd, "_无DOI_按题名找.txt"), "w").write("\n".join(f"{r['title']} ({r['journal']} {r['year']})" for r in nodoi) + "\n")

    # 勾选页
    groups = collections.OrderedDict()
    for r in out:
        groups.setdefault(r["group"], collections.OrderedDict()).setdefault(r["publisher"], []).append(r)
    css = """body{font:14px/1.5 -apple-system,'PingFang SC',sans-serif;margin:24px;max-width:1200px;color:#222}
h1{font-size:20px}h2{font-size:17px;margin-top:28px;border-bottom:2px solid #333}h3{font-size:15px;margin:16px 0 4px}
table{border-collapse:collapse;width:100%;font-size:13px}td,th{border-bottom:1px solid #eee;padding:3px 6px;text-align:left;vertical-align:top}
tr.done td{color:#aaa;text-decoration:line-through}.p1{color:#b00020;font-weight:600}.p2{color:#c25e00}.muted{color:#777}
.bar{position:sticky;top:0;background:#fff;padding:6px 0;border-bottom:1px solid #ddd}"""
    parts = [f"<!doctype html><meta charset=utf-8><title>全文下载清单 2026-11-27</title><style>{css}</style>",
             f"<h1>全文下载清单（{len(out)} 条，已去掉交接包里有全文的 {len(covered)} 篇）</h1>",
             "<div class=bar>勾选会保存在本浏览器。优先级：<span class=p1>1 皮下/肌注</span>，<span class=p2>2 局部注射/关节腔/牙周/眼部</span>，"
             "3 途径未标，4 其他途径。 <span id=cnt></span></div>"]
    for g, pubs in groups.items():
        n = sum(len(v) for v in pubs.values())
        parts.append(f"<h2>{html.escape(g)}（{n}）</h2>")
        for p, rows in sorted(pubs.items(), key=lambda kv: -len(kv[1])):
            parts.append(f"<h3>{html.escape(p)}（{len(rows)}）</h3><table><tr><th></th><th>优先级</th><th>DOI</th><th>年</th><th>期刊</th><th>题名</th></tr>")
            for r in sorted(rows, key=lambda r: (r["priority"], r["year"] or "")):
                link = f"https://doi.org/{r['doi']}" if r["doi"] else "https://scholar.google.com/scholar?q=" + html.escape(r["title"] or "")
                extra = f" · <a href='{html.escape(r['oa_pdf'])}' target=_blank>PDF</a>" if r.get("oa_pdf") else ""
                parts.append(f"<tr id='{html.escape(r['doi'] or r['title'][:40])}'><td><input type=checkbox></td>"
                             f"<td class=p{r['priority']}>{r['priority']}</td><td><a href='{link}' target=_blank>{html.escape(r['doi'] or '（无 DOI）')}</a>{extra}</td>"
                             f"<td>{html.escape(str(r['year'] or ''))}</td><td class=muted>{html.escape(r['journal'] or '')}</td>"
                             f"<td>{html.escape(r['title'] or '')}</td></tr>")
            parts.append("</table>")
    parts.append("""<script>
const K='dl-2026-11-27';const st=JSON.parse(localStorage.getItem(K)||'{}');
function upd(){const all=document.querySelectorAll('tr[id]');let d=0;all.forEach(tr=>{if(tr.classList.contains('done'))d++});
document.getElementById('cnt').textContent=`已下 ${d} / ${all.length}`;}
document.querySelectorAll('tr[id]').forEach(tr=>{const cb=tr.querySelector('input');if(st[tr.id]){cb.checked=true;tr.classList.add('done')}
cb.addEventListener('change',()=>{st[tr.id]=cb.checked;tr.classList.toggle('done',cb.checked);localStorage.setItem(K,JSON.stringify(st));upd();});});upd();
</script>""")
    open(f"{S}/download_checklist_2026-11-27.html", "w", encoding="utf-8").write("\n".join(parts))

    # 相图检索的可选大批
    opt = []
    for r in csv.DictReader(open(f"{S}/phase/phase_records_screened.csv", encoding="utf-8-sig")):
        code = r.get("screen") or r.get("code") or r.get("phase_screen") or ""
        if code[:1] != "Y" or r.get("pmcid"):
            continue
        d = nd(r.get("doi"))
        if in_handoff(d, r.get("title")) or d in seen:
            continue
        opt.append({"publisher": publisher(d), "doi": d, "year": r.get("year"), "journal": r.get("journal"),
                    "title": r.get("title"), "pmid": r.get("pmid")})
    if opt:
        with open(f"{S}/download_phase_optional.csv", "w", encoding="utf-8-sig", newline="") as fh:
            w = csv.DictWriter(fh, list(opt[0].keys()))
            w.writeheader()
            w.writerows(sorted(opt, key=lambda r: (r["publisher"], r["year"] or "")))

    c = collections.Counter(r["group"] for r in out)
    print("groups:", dict(sorted(c.items())))
    print("covered by handoff:", len(covered))
    need = [r for r in out if not r["group"].startswith("2")]
    print("need download by publisher:", collections.Counter(r["publisher"] for r in need).most_common())
    print("priority (need):", collections.Counter(r["priority"] for r in need).most_common())
    print("phase optional:", len(opt), collections.Counter(r["publisher"] for r in opt).most_common(8))


if __name__ == "__main__":
    main()
