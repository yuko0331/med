"""查付费文献有没有合法的开放获取（OA）版本：OpenAlex 按 DOI 查 best_oa_location。只查元数据，不下载。

用法：python3 -I src/lc_search/oa_check.py <records.csv> <out.csv> [--extra-pmids 1,2,3]
  records.csv：data/raw/search/lc_all_routes_records.csv（取 title_screen=I 且没有 PMC 全文的）
  --extra-pmids：有 PMCID 但 PMC 不给全文的，也一起查
输出列：pmid, doi, year, journal, title, is_oa, oa_status, pdf_url, landing_url, host, version, license
"""
import argparse, csv, json, time, urllib.request, urllib.parse


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("records")
    ap.add_argument("out")
    ap.add_argument("--extra-pmids", default="")
    a = ap.parse_args()
    extra = set(x for x in a.extra_pmids.split(",") if x)
    rows = [r for r in csv.DictReader(open(a.records, encoding="utf-8-sig"))
            if r["title_screen"] == "I" and (not r["pmcid"] or r["pmid"] in extra)]
    out = []
    for r in rows:
        rec = {k: r[k] for k in ("pmid", "doi", "year", "journal", "title")}
        rec.update(is_oa="", oa_status="", pdf_url="", landing_url="", host="", version="", license="")
        if r["doi"]:
            url = ("https://api.openalex.org/works/doi:" + urllib.parse.quote(r["doi"]) +
                   "?select=id,open_access,best_oa_location")
            for attempt in range(3):
                try:
                    with urllib.request.urlopen(url, timeout=30) as resp:
                        d = json.loads(resp.read())
                    oa = d.get("open_access") or {}
                    b = d.get("best_oa_location") or {}
                    src = b.get("source") or {}
                    rec.update(is_oa=oa.get("is_oa"), oa_status=oa.get("oa_status"),
                               pdf_url=b.get("pdf_url") or "", landing_url=b.get("landing_page_url") or "",
                               host=src.get("display_name") or "", version=b.get("version") or "",
                               license=b.get("license") or "")
                    break
                except urllib.error.HTTPError as e:
                    if e.code == 404:
                        rec["oa_status"] = "not_in_openalex"
                        break
                    time.sleep(1 + attempt)
                except Exception:
                    time.sleep(1 + attempt)
            time.sleep(0.2)
        out.append(rec)
    with open(a.out, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=list(out[0].keys()))
        w.writeheader()
        w.writerows(out)
    from collections import Counter
    print("checked:", len(out))
    print("oa_status:", Counter(str(x["oa_status"]) for x in out).most_common())
    print("with pdf_url:", sum(1 for x in out if x["pdf_url"]))
    print("hosts (pdf):", Counter(x["host"] for x in out if x["pdf_url"]).most_common(12))


if __name__ == "__main__":
    main()
