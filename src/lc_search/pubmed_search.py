"""全途径液晶凝胶检索：esearch 各检索式 → 并集 → efetch 摘要 → records.json
用法：python3 -I pubmed_wide.py <outdir>
"""
import json, sys, time, os, urllib.request, urllib.parse
import xml.etree.ElementTree as ET

OUT = sys.argv[1]
os.makedirs(OUT, exist_ok=True)
EU = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/"

A = ('("liquid crystal*"[tiab] OR "liquid crystalline"[tiab] OR "liquid-crystalline"[tiab] '
     'OR lyotropic[tiab] OR "cubic phase*"[tiab] OR "bicontinuous cubic"[tiab] '
     'OR "hexagonal phase*"[tiab] OR "hexagonal mesophase*"[tiab] OR "reversed hexagonal"[tiab] '
     'OR "reverse hexagonal"[tiab] OR "inverse hexagonal"[tiab] OR "inverted hexagonal"[tiab] '
     'OR mesophase*[tiab] OR "non-lamellar"[tiab] OR nonlamellar[tiab] OR FluidCrystal[tiab] '
     'OR "micellar cubic"[tiab] OR "sponge phase"[tiab])')
B = ('(monoolein[tiab] OR "glyceryl monooleate"[tiab] OR "glycerol monooleate"[tiab] '
     'OR "glyceryl mono-oleate"[tiab] OR "glycerol mono-oleate"[tiab] OR GMO[tiab] '
     'OR monoglyceride*[tiab] OR monoacylglycerol*[tiab] OR phytantriol[tiab] '
     'OR "glycerol dioleate"[tiab] OR "glyceryl dioleate"[tiab] OR GDO[tiab] OR diolein[tiab] '
     'OR "sorbitan monooleate"[tiab] OR "sorbitan trioleate"[tiab] OR "Span 80"[tiab] OR "Span 85"[tiab] '
     'OR phosphatidylcholine[tiab] OR lecithin*[tiab] OR phospholipid*[tiab] '
     'OR "glyceryl monolinoleate"[tiab] OR "glycerol monolinoleate"[tiab] OR monolinolein[tiab] '
     'OR "glyceryl monostearate"[tiab] OR tocopherol*[tiab] OR tocopheryl[tiab] OR "oleic acid"[tiab] '
     'OR "fatty acid*"[tiab] OR lipid*[tiab] OR amphiphil*[tiab] OR Myverol[tiab] OR Rylo[tiab] '
     'OR Brij[tiab] OR polyoxyethylene[tiab] OR poloxamer*[tiab] OR Pluronic*[tiab] OR surfactant*[tiab])')
C = ('(gel[tiab] OR gels[tiab] OR hydrogel*[tiab] OR depot*[tiab] OR "in situ"[tiab] OR precursor*[tiab] '
     'OR preformulation*[tiab] OR "pre-formulation*"[tiab] OR implant*[tiab] OR inject*[tiab] '
     'OR "sustained release"[tiab] OR "sustained-release"[tiab] OR "controlled release"[tiab] '
     'OR "prolonged release"[tiab] OR "extended release"[tiab] OR "long-acting"[tiab] '
     'OR "drug release"[tiab] OR release[tiab] OR "drug delivery"[tiab] OR "drug carrier*"[tiab] '
     'OR "delivery system*"[tiab])')

QUERIES = {
    "Q1_main": f"{A} AND {B} AND {C}",
    "Q2_lc_depot_any_amphiphile": f'{A} AND (inject*[tiab] OR depot*[tiab] OR "in situ"[tiab] OR implant*[tiab])',
    "Q3_lc_gel_phrases": ('("cubic gel*"[tiab] OR "hexagonal gel*"[tiab] OR "liquid crystal gel*"[tiab] '
                          'OR "liquid crystalline gel*"[tiab] OR "mesophase gel*"[tiab] OR "lyotropic gel*"[tiab] '
                          'OR "liquid crystal-forming"[tiab] OR "liquid crystal forming"[tiab] OR LCFS[tiab])'),
    "Q4_mesh": f'"Liquid Crystals"[Mesh] AND {B} AND {C}',
    "Q5_brand": ('(FluidCrystal[tiab] OR CAM2038[tiab] OR CAM2029[tiab] OR CAM2043[tiab] OR CAM2032[tiab] '
                 'OR CAM4071[tiab] OR CAM4072[tiab] OR Buvidal[tiab] OR Brixadi[tiab] OR Oczyesa[tiab] OR episil[tiab])'),
}


def post(endpoint, data):
    body = urllib.parse.urlencode(data).encode()
    for attempt in range(4):
        try:
            with urllib.request.urlopen(EU + endpoint, data=body, timeout=60) as r:
                return r.read()
        except Exception as e:  # 网络抖动重试
            time.sleep(2 + 2 * attempt)
            last = e
    raise last


ids_by_q = {}
counts = {}
for name, q in QUERIES.items():
    raw = post("esearch.fcgi", {"db": "pubmed", "term": q, "retmax": 9999, "retmode": "json", "tool": "litsearch"})
    r = json.loads(raw)["esearchresult"]
    counts[name] = int(r["count"])
    ids_by_q[name] = r["idlist"]
    assert len(r["idlist"]) == counts[name], (name, counts[name], len(r["idlist"]))
    time.sleep(0.4)
    print(f"{name}: {counts[name]}")

union = sorted({i for v in ids_by_q.values() for i in v}, key=int)
print("union:", len(union))
json.dump({"queries": QUERIES, "counts": counts, "ids_by_query": ids_by_q, "union": union,
           "run_date": time.strftime("%Y-%m-%d")}, open(os.path.join(OUT, "search.json"), "w"))


def text(el):
    return "".join(el.itertext()).strip() if el is not None else ""


qsets = {q: set(v) for q, v in ids_by_q.items()}
records = []
for i in range(0, len(union), 200):
    batch = union[i:i + 200]
    raw = post("efetch.fcgi", {"db": "pubmed", "id": ",".join(batch), "retmode": "xml", "tool": "litsearch"})
    open(os.path.join(OUT, f"efetch_{i // 200:03d}.xml"), "wb").write(raw)
    root = ET.fromstring(raw)
    for art in root.iter("PubmedArticle"):
        mc = art.find("MedlineCitation")
        pmid = text(mc.find("PMID"))
        a = mc.find("Article")
        title = text(a.find("ArticleTitle"))
        abst = " ".join(
            ((t.get("Label") + ": ") if t.get("Label") else "") + text(t)
            for t in a.findall("Abstract/AbstractText"))
        journal = text(a.find("Journal/ISOAbbreviation")) or text(a.find("Journal/Title"))
        year = text(a.find("Journal/JournalIssue/PubDate/Year"))
        if not year:
            md = text(a.find("Journal/JournalIssue/PubDate/MedlineDate"))
            year = md[:4]
        doi = ""
        for aid in art.findall("PubmedData/ArticleIdList/ArticleId"):
            if aid.get("IdType") == "doi":
                doi = text(aid)
        if not doi:
            for el in a.findall("ELocationID"):
                if el.get("EIdType") == "doi":
                    doi = text(el)
        ptypes = [text(p) for p in a.findall("PublicationTypeList/PublicationType")]
        lang = [text(l) for l in a.findall("Language")]
        mesh = [text(m.find("DescriptorName")) for m in mc.findall("MeshHeadingList/MeshHeading")]
        records.append({"pmid": pmid, "title": title, "abstract": abst, "journal": journal,
                        "year": year, "doi": doi, "pub_types": ptypes, "language": lang, "mesh": mesh,
                        "queries": [q for q, s in qsets.items() if pmid in s]})
    time.sleep(0.4)
    print(f"fetched {min(i + 200, len(union))}/{len(union)}")

json.dump(records, open(os.path.join(OUT, "records.json"), "w"), ensure_ascii=False)
print("records:", len(records))
