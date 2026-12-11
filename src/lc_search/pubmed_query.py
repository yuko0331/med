"""通用 PubMed 检索：读一个检索式 JSON，esearch 各式 → 并集 → efetch 摘要 → records.json
用法：python3 -I src/lc_search/pubmed_query.py <queries.json> <outdir>
queries.json：{"名字": "检索式", ...}
"""
import json, os, sys, time, urllib.request, urllib.parse
import xml.etree.ElementTree as ET

EU = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/"


def post(endpoint, data):
    body = urllib.parse.urlencode(data).encode()
    last = None
    for attempt in range(4):
        try:
            with urllib.request.urlopen(EU + endpoint, data=body, timeout=60) as r:
                return r.read()
        except Exception as e:
            last = e
            time.sleep(2 + 2 * attempt)
    raise last


def text(el):
    return "".join(el.itertext()).strip() if el is not None else ""


def main():
    queries = json.load(open(sys.argv[1], encoding="utf-8"))
    out = sys.argv[2]
    os.makedirs(out, exist_ok=True)
    ids_by_q, counts = {}, {}
    for name, q in queries.items():
        r = json.loads(post("esearch.fcgi", {"db": "pubmed", "term": q, "retmax": 9999, "retmode": "json",
                                             "tool": "litsearch"}))["esearchresult"]
        counts[name] = int(r["count"])
        ids_by_q[name] = r["idlist"]
        print(f"{name}: {counts[name]}", flush=True)
        time.sleep(0.4)
    union = sorted({i for v in ids_by_q.values() for i in v}, key=int)
    print("union:", len(union), flush=True)
    json.dump({"queries": queries, "counts": counts, "ids_by_query": ids_by_q, "union": union,
               "run_date": time.strftime("%Y-%m-%d")}, open(os.path.join(out, "search.json"), "w"))
    qsets = {q: set(v) for q, v in ids_by_q.items()}
    recs = []
    for i in range(0, len(union), 200):
        root = ET.fromstring(post("efetch.fcgi", {"db": "pubmed", "id": ",".join(union[i:i + 200]),
                                                  "retmode": "xml", "tool": "litsearch"}))
        for art in root.iter("PubmedArticle"):
            mc = art.find("MedlineCitation")
            a = mc.find("Article")
            pmid = text(mc.find("PMID"))
            abst = " ".join(((t.get("Label") + ": ") if t.get("Label") else "") + text(t)
                            for t in a.findall("Abstract/AbstractText"))
            year = text(a.find("Journal/JournalIssue/PubDate/Year")) or text(
                a.find("Journal/JournalIssue/PubDate/MedlineDate"))[:4]
            doi = next((text(x) for x in art.findall("PubmedData/ArticleIdList/ArticleId")
                        if x.get("IdType") == "doi"), "")
            recs.append({"pmid": pmid, "title": text(a.find("ArticleTitle")), "abstract": abst,
                         "journal": text(a.find("Journal/ISOAbbreviation")) or text(a.find("Journal/Title")),
                         "year": year, "doi": doi,
                         "pub_types": [text(p) for p in a.findall("PublicationTypeList/PublicationType")],
                         "queries": [q for q, s in qsets.items() if pmid in s]})
        time.sleep(0.4)
    json.dump(recs, open(os.path.join(out, "records.json"), "w"), ensure_ascii=False)
    print("records:", len(recs))


if __name__ == "__main__":
    main()
