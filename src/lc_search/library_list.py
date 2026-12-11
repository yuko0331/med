"""生成"需要图书馆权限"的文献清单：按优先级排序的 CSV + 可导入 Zotero 的 RIS。

用法：python3 -I src/lc_search/library_list.py <records.csv> <oa_check.csv> <out_prefix>
优先级（越小越先）：
  1 皮下 / 肌注（注射贮库，主线）
  2 其他局部注射或植入：瘤内、神经周围、关节腔、牙周、眼部
  3 摘要没写途径（多为体外处方研究，释放数据同样有用）
  4 局部/透皮、口腔黏膜、阴道、鼻腔、直肠、口服
同一优先级内按年份从新到旧。已有直链 OA PDF 的单列为 "oa_pdf"，不必走图书馆。
"""
import csv, sys
from collections import Counter

PUB = {"10.1016": "Elsevier (ScienceDirect)", "10.1208": "Springer (AAPS)", "10.1007": "Springer",
       "10.1021": "ACS", "10.1080": "Taylor & Francis", "10.3109": "Taylor & Francis (Informa)",
       "10.1039": "RSC", "10.1002": "Wiley", "10.1111": "Wiley", "10.3390": "MDPI", "10.2174": "Bentham",
       "10.1248": "J-STAGE (Japan)", "10.5650": "J-STAGE (Japan)", "10.1166": "ASP", "10.1155": "Hindawi",
       "10.2147": "Dove", "10.1088": "IOP", "10.1063": "AIP", "10.4103": "Wolters Kluwer Medknow",
       "10.1515": "De Gruyter", "10.1371": "PLoS", "10.1038": "Nature", "10.1142": "World Scientific"}


def tier(routes):
    r = set(routes.split(";")) if routes else set()
    if r & {"sc", "im"}:
        return 1
    if r & {"local_injection", "intra_articular", "periodontal_dental", "ocular"}:
        return 2
    if not r or r <= {"iv"}:
        return 3
    return 4


def main():
    recs, oa, prefix = sys.argv[1:4]
    oamap = {r["pmid"]: r for r in csv.DictReader(open(oa, encoding="utf-8-sig"))}
    rows = []
    for r in csv.DictReader(open(recs, encoding="utf-8-sig")):
        if r["pmid"] not in oamap:
            continue
        o = oamap[r["pmid"]]
        pub = PUB.get(r["doi"].split("/")[0], r["doi"].split("/")[0] or "no DOI") if r["doi"] else "no DOI"
        rows.append({"priority": tier(r["routes"]), "pmid": r["pmid"], "year": r["year"], "journal": r["journal"],
                     "publisher": pub, "routes": r["routes"], "title": r["title"], "doi": r["doi"],
                     "doi_url": f"https://doi.org/{r['doi']}" if r["doi"] else "",
                     "oa_status": o["oa_status"], "oa_pdf": o["pdf_url"], "oa_landing": o["landing_url"]})
    rows.sort(key=lambda x: (x["priority"], -int(x["year"] or 0), x["pmid"]))
    with open(prefix + ".csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
    with open(prefix + ".ris", "w", encoding="utf-8") as f:
        for x in rows:
            f.write("TY  - JOUR\n")
            f.write(f"TI  - {x['title']}\n")
            f.write(f"JO  - {x['journal']}\n")
            f.write(f"PY  - {x['year']}\n")
            if x["doi"]:
                f.write(f"DO  - {x['doi']}\n")
                f.write(f"UR  - {x['doi_url']}\n")
            f.write(f"AN  - PMID:{x['pmid']}\n")
            f.write(f"N1  - priority {x['priority']}; routes {x['routes'] or 'NR'}; OA {x['oa_status'] or 'NR'}\n")
            f.write("ER  - \n\n")
    need = [x for x in rows if not x["oa_pdf"]]
    print("total:", len(rows), "| with OA pdf link:", len(rows) - len(need), "| need library:", len(need))
    print("need library by priority:", sorted(Counter(x["priority"] for x in need).items()))
    print("need library by publisher:", Counter(x["publisher"] for x in need).most_common(10))


if __name__ == "__main__":
    main()
