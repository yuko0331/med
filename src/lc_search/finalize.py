"""合并规则分诊 + 标题筛选决定，查 PMC 全文可得性，输出 CSV / 统计
用法：python3 -I finalize_wide.py <scratch> <repo_out_dir>
标题筛选代码：I 纳入（体相液晶制剂，有释放/渗透/PK 迹象）；D 分散体（cubosome、纳米粒、cubosomal gel、微粒）；
P 相态/结构/方法研究（无释放，留给相态模型）；E 液晶乳膏/乳剂（低优先级）；X 排除（噪声）
"""
import json, sys, os, time, csv, urllib.request, urllib.parse
from collections import Counter

S, OUT = sys.argv[1], sys.argv[2]
os.makedirs(OUT, exist_ok=True)
tri = json.load(open(f"{S}/wide/triage3.json"))
search = json.load(open(f"{S}/wide/search.json"))

X = """188825 192304 921991 942862 1433872 1499317 1986777 2001372 2015073 2248969 2350550 2833307 3038168 3207753
3812638 6420334 6651817 7647237 7731033 7884630 7890719 7937547 8399215 8476922 8670725 8770209 9705984 10328911
10467143 10545361 11053130 11432735 11509950 12185647 12381734 12568615 12711160 14705191 15072926 15737204 15760075
15848412 15913043 16054724 16207017 16329937 16463138 16608360 16713351 16922529 16935955 16983097 17045560 17152984
17263351 17502130 17766347 17939702 18200505 18247485 18507403 18587650 19272094 19301297 19324006 19417502 19653284
19732494 20013412 20195831 20298780 20355858 20574997 20977247 21347568 21809827 22060020 22147685 22540018 22591609
22677417 22778490 22794497 23071814 23194302 23732806 23742726 23936681 24274164 24369010 24652068 24810240 24940775
25409414 25554088 25757641 26125515 26439800 26457761 26682643 27294110 27714346 27750410 27993017
28125111 28207179 28251859 28734478 28761831 28875161 29102550 29339288 29343618 29524770 29660277 30298737 30356238
30391337 30501184 31479973 32258402 32455340 32548917 32698376 32971175 33158192 33347764 33989909 34305176 34474895
34897362 34909285 34955019 35151995 35214026 35557856 35757855 35868704 35899474 36322397 36362002 36469414 36724005
37068101 37112094 37229615 37391876 37446420 37484344 37669726 37774758 38220494 38848796 39065849 39955730 40159012
40241408 40273768 40499601 40754981 40913753 40946178 41014481 41039883 41570535 42011525 42063268 42537415 42825802""".split()
E = "2597335 15554222 17454055 18937361 19616085 31323372 34391854".split()
P = """7658342 11163344 11690002 16851445 17929809 19086790 19928787 21495722 23319166 23350691 23705681 24916196 26824251
27002682 27315326 27318039 28528851 29655147 30929450 32035327 32418433 34144300 35015016 36625135 36839895 37403522
37819242 38754200 38852356 39837245 41087663 41192230 42685982""".split()
D = """21237267 21668004 23006538 24015508 26319637 26573367 28276277 30202219 33410653 33621518 33908759 34582029
35183999 35373629 35456619 35499959 35983479 38614153 39911446 41487490 41707886 42083971 42476274 42764775 43023290
24479677""".split()
dec = {**{p: "X" for p in X}, **{p: "E" for p in E}, **{p: "P" for p in P}, **{p: "D" for p in D}}
assert len(dec) == len(X) + len(E) + len(P) + len(D), "代码重复"

for x in tri:
    if x["bucket"] == "candidate_release":
        x["screen"] = dec.get(x["pmid"], "I")
    else:
        x["screen"] = ""
stray = [p for p in dec if p not in {x["pmid"] for x in tri if x["bucket"] == "candidate_release"}]
assert not stray, f"决定里有不在候选中的 PMID: {stray}"

# PMC 全文可得性（NCBI ID Converter，每次最多 200 个）
need = [x["pmid"] for x in tri if x["screen"] in ("I", "D", "P", "E")]
pmc = {}
for i in range(0, len(need), 200):
    q = urllib.parse.urlencode({"ids": ",".join(need[i:i + 200]), "format": "json", "tool": "litsearch"})
    url = "https://www.ncbi.nlm.nih.gov/pmc/utils/idconv/v1.0/?" + q
    for attempt in range(4):
        try:
            with urllib.request.urlopen(url, timeout=60) as r:
                d = json.loads(r.read())
            break
        except Exception as e:
            time.sleep(2 + 2 * attempt)
    else:
        raise RuntimeError("idconv failed")
    for rec in d.get("records", []):
        if rec.get("pmcid"):
            pmc[str(rec.get("pmid"))] = rec["pmcid"]
    time.sleep(0.4)

rows = []
for x in tri:
    rows.append({"pmid": x["pmid"], "year": x["year"], "journal": x["journal"], "doi": x["doi"],
                 "title": x["title"], "queries": ";".join(x["queries"]), "rule_bucket": x["bucket"],
                 "form": x["form"], "routes": ";".join(x["routes"]), "title_screen": x["screen"],
                 "pmcid": pmc.get(x["pmid"], "")})
rows.sort(key=lambda r: (r["title_screen"] == "", r["title_screen"], -int(r["year"] or 0), r["pmid"]))
with open(os.path.join(OUT, "lc_all_routes_records.csv"), "w", newline="", encoding="utf-8-sig") as f:
    w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
    w.writeheader()
    w.writerows(rows)
json.dump({"run_date": search["run_date"], "queries": search["queries"], "counts": search["counts"],
           "n_union": len(search["union"]), "n_records": len(tri)},
          open(os.path.join(OUT, "lc_all_routes_search.json"), "w"), ensure_ascii=False, indent=2)

inc = [x for x in tri if x["screen"] == "I"]
print("title_screen:", dict(Counter(x["screen"] for x in tri if x["screen"])))
print("I with PMC full text:", sum(1 for x in inc if x["pmid"] in pmc), "/", len(inc))
print("D/P/E with PMC:", {k: sum(1 for x in tri if x["screen"] == k and x["pmid"] in pmc) for k in "DPE"})
rc = Counter(rt for x in inc for rt in x["routes"])
print("I routes:", rc.most_common(), "| no route:", sum(1 for x in inc if not x["routes"]))
print("I form:", dict(Counter(x["form"] for x in inc)))
dec_ = Counter((int(x["year"]) // 5) * 5 for x in inc if x["year"].isdigit())
print("I by 5y:", sorted(dec_.items()))
sc = [l.strip() for l in open(f"{S}/sc_included.txt") if l.strip()]
by = {x["pmid"]: x for x in tri}
print("SC-included after screen:", dict(Counter(by[p]["screen"] or by[p]["bucket"] for p in sc)))
print("other pools:", {b: sum(1 for x in tri if x["bucket"] == b) for b in
                      ("dispersion", "lc_formulation_no_release", "phase_or_membrane", "review", "clinical")})
json.dump({"pmc": pmc}, open(f"{S}/wide/pmc_map.json", "w"))
