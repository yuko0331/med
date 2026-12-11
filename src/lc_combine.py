"""把 PMC 批（76 篇）和交接包 PDF 批（63 篇）合并成总库，去掉两批重复的文献。

用法：python3 -I src/lc_combine.py [--out-json data/raw/extraction/lc_total_v1.json] [--out data/processed/lc_total_v1]

输入：
  data/raw/extraction/lc_v1_all_fig.json        PMC 批（正文 + 扒图）
  data/raw/extraction/lc_v1_pdf_all.json        交接包 PDF 批（正文 + 扒图）
  data/processed/lc_v1_fig/、lc_v1_pdf_figdata/  两批的扒图明细表
  data/processed/handoff_v13/studies.csv        交接包研究 ID → DOI / PMID / 题名 / 分层（不取 pdf 路径列）
  data/raw/search/lc_all_routes_records.csv     PMC 批的题录（DOI / 题名 / 年份 / 期刊）

重复文献：按 DOI、PMID、题名前 45 个字符匹配。两份都有时保留 PMC 那份：JATS 全文的表格结构完整，图是出版方原图；
    5 篇逐篇比过数据量，PMC 版都不少于 PDF 版（B8L5AS8H 的 PDF 版处方多一倍是同一组处方的两套名字，已在合并时修正）。

输出（--out 目录）：
  studies.csv        每篇一行：study_id、batch、pmid、doi、题名、途径（原文 + 归类）、交接包分层、各类数据条数、重复说明
  lc_flatten 全套表   formulations、components_long、phase、rheology、release_tests、release_points_text、
                     release_labels、invivo、permeation、availability；第一列 study_id，第二列 batch
  fig_*.csv          两批扒图明细表合并：释放曲线点、相图实测点、相图网格点、扒图与正文对比、没对上 / 有歧义的曲线
study_id：PMC 批是 PMID，交接包批是交接包研究 ID（8 位字母数字），两者不会撞。
"""
import argparse, csv, json, os, re, subprocess, sys, collections

PMC_JSON = "data/raw/extraction/lc_v1_all_fig.json"
PDF_JSON = "data/raw/extraction/lc_v1_pdf_all.json"
FIG_DIRS = {"pmc": "data/processed/lc_v1_fig", "handoff_pdf": "data/processed/lc_v1_pdf_figdata"}
HANDOFF_STUDIES = "data/processed/handoff_v13/studies.csv"
RECORDS = "data/raw/search/lc_all_routes_records.csv"
FIG_TABLES = ["release_curves_digitized", "phase_marks_digitized", "phase_grid_digitized", "digitize_vs_text",
              "release_series_unmapped", "release_series_ambiguous", "text_superseded_by_figure"]

ROUTE_GROUPS = [  # 按顺序匹配，先具体后笼统
    ("subcutaneous", r"subcutan|\bs\.?c\.?\b"),
    ("intramuscular", r"intramuscul|\bi\.?m\.?\b"),
    ("local_injection", r"intra-?articular|periodont|intratumor|intra-?vitreal|intravitreal|intracameral|perineural|"
                        r"nerve block|implant|bone cavit|intra-?peritoneal|wound|surgical site|infiltrat|"
                        r"trans-?arterial|intra-?arterial|epicardi"),
    ("injectable_unspecified", r"inject|parenteral|depot"),
    ("intravenous", r"intraven|\bi\.?v\.?\b"),
    ("oral", r"\boral|gastro|intestin|colon"),
    ("ocular", r"ocular|ophthalm|\beye"),
    ("topical_transdermal", r"topical|dermal|transdermal|skin|cutaneous|microneedle"),
    ("mucosal", r"vagin|rectal|nasal|buccal|mucos|sublingual|pulmon|inhal"),
]


def route_group(text):
    t = str(text or "").lower()
    if not t or t == "none":
        return "unspecified"
    for g, pat in ROUTE_GROUPS:
        if re.search(pat, t):
            return g
    return "other"


def norm_doi(x):
    x = str(x or "").strip().lower()
    x = re.sub(r"^https?://(dx\.)?doi\.org/", "", x)
    return x or None


def norm_title(x):
    return re.sub(r"[^a-z0-9]", "", str(x or "").lower())[:45] or None


def read_csv(p):
    return list(csv.DictReader(open(p, encoding="utf-8-sig")))


def write_csv(p, rows, keys=None):
    keys = keys or list(dict.fromkeys(k for r in rows for k in r))
    with open(p, "w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, keys, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out-json", default="data/raw/extraction/lc_total_v1.json")
    ap.add_argument("--out", default="data/processed/lc_total_v1")
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)

    pmc = json.load(open(PMC_JSON, encoding="utf-8"))["papers"]
    pdf = json.load(open(PDF_JSON, encoding="utf-8"))["papers"]
    rec = {r["pmid"]: r for r in read_csv(RECORDS)}
    ho = {r["study_id"]: r for r in read_csv(HANDOFF_STUDIES)}

    meta = {}
    for p in pmc:
        r = rec.get(p["pmid"], {})
        meta[p["pmid"]] = {"study_id": p["pmid"], "batch": "pmc", "pmid": p["pmid"], "pmcid": p.get("pmcid") or r.get("pmcid"),
                           "doi": norm_doi(p.get("doi") or r.get("doi")), "title": r.get("title"),
                           "year": p.get("year") or r.get("year"), "journal": p.get("journal") or r.get("journal"),
                           "handoff_scope": None}
    for p in pdf:
        h = ho.get(p["pmid"], {})
        meta[p["pmid"]] = {"study_id": p["pmid"], "batch": "handoff_pdf", "pmid": (h.get("pmid") or "").strip() or None,
                           "pmcid": p.get("pmcid"), "doi": norm_doi(h.get("doi") or p.get("doi")), "title": h.get("title"),
                           "year": p.get("year"), "journal": p.get("journal"), "handoff_scope": h.get("scope")}

    # 重复文献：交接包批里和 PMC 批同一篇的，保留 PMC 那份
    by_doi = {m["doi"]: s for s, m in meta.items() if m["batch"] == "pmc" and m["doi"]}
    by_pmid = {m["pmid"]: s for s, m in meta.items() if m["batch"] == "pmc" and m["pmid"]}
    by_title = {norm_title(m["title"]): s for s, m in meta.items() if m["batch"] == "pmc" and norm_title(m["title"])}
    dropped = {}
    for p in pdf:
        m = meta[p["pmid"]]
        hit = [(w, s) for w, s in (("DOI", by_doi.get(m["doi"])), ("PMID", by_pmid.get(m["pmid"])),
                                   ("题名", by_title.get(norm_title(m["title"])))) if s]
        if hit:
            keep = hit[0][1]
            how = "、".join(sorted({w for w, s in hit if s == keep}))
            dropped[p["pmid"]] = keep
            meta[keep]["dup_note"] = f"交接包里也有（{p['pmid']}，按 {how} 对上）；保留 PMC 版"
            meta[p["pmid"]]["dup_note"] = f"与 PMC 批 {keep} 是同一篇，已去掉"

    papers = []
    for p, batch in [(x, "pmc") for x in pmc] + [(x, "handoff_pdf") for x in pdf]:
        if p["pmid"] in dropped:
            continue
        m = meta[p["pmid"]]
        q = dict(p)
        q.update({"study_id": m["study_id"], "batch": batch, "pmid_true": m["pmid"], "doi": m["doi"], "title": m["title"],
                  "year": m["year"], "journal": m["journal"], "handoff_scope": m["handoff_scope"]})
        papers.append(q)
    json.dump({"schema": "lc_total_v1", "sources": [PMC_JSON, PDF_JSON],
               "note": f"PMC {len(pmc)} 篇 + 交接包 PDF {len(pdf)} 篇，去掉重复 {len(dropped)} 篇（保留 PMC 版）",
               "dropped_duplicates": dropped, "papers": papers},
              open(a.out_json, "w", encoding="utf-8"), ensure_ascii=False, indent=1)

    # 拍平（lc_flatten 以 pmid 字段为键，这里就是 study_id），再把列名改成 study_id、加 batch
    r = subprocess.run([sys.executable, "-I", "src/lc_flatten.py", "--in", a.out_json, "--out", a.out],
                       capture_output=True, text=True)
    if r.returncode:
        sys.exit(r.stderr)
    flatten_summary = [l for l in r.stdout.splitlines() if l.strip()][:2]
    batch_of = {p["study_id"]: p["batch"] for p in papers}
    tables = {}
    for fn in sorted(os.listdir(a.out)):
        if not fn.endswith(".csv") or fn.startswith("fig_") or fn == "studies.csv":
            continue
        rows = read_csv(os.path.join(a.out, fn))
        if not rows or "pmid" not in rows[0]:
            continue
        out = [{"study_id": x["pmid"], "batch": batch_of.get(x["pmid"]), **{k: v for k, v in x.items() if k != "pmid"}} for x in rows]
        write_csv(os.path.join(a.out, fn), out)
        tables[fn[:-4]] = out

    # 扒图明细表：两批合并，去掉被去重的那份
    def sid_of(row):
        if row.get("pmid"):
            return row["pmid"]
        return re.sub(r"_fig\w*$", "", row.get("task_id", "")) or None

    figs = {}
    for name in FIG_TABLES:
        rows = []
        for batch, d in FIG_DIRS.items():
            p = os.path.join(d, name + ".csv")
            if not os.path.exists(p):
                continue
            for x in read_csv(p):
                sid = sid_of(x)
                if sid in dropped:
                    continue
                rows.append({"study_id": sid, "batch": batch, **{k: v for k, v in x.items() if k != "pmid"}})
        if rows:
            write_csv(os.path.join(a.out, f"fig_{name}.csv"), rows)
        figs[name] = rows

    # 文献表
    cnt = lambda t: collections.Counter(x["study_id"] for x in tables.get(t, []))
    nf, nph, nrh, niv = cnt("formulations"), cnt("phase"), cnt("rheology"), cnt("invivo")
    cls = collections.defaultdict(collections.Counter)
    for x in tables.get("release_labels", []):
        cls[x["study_id"]][x["release_class"] if x["release_class"] in ("A", "B", "C") else "undetermined"] += 1
    fpts = collections.Counter(x["study_id"] for x in figs.get("release_curves_digitized", []))
    marks = collections.Counter(x["study_id"] for x in figs.get("phase_marks_digitized", []))
    study_rows = []
    for p in papers:
        m = meta[p["study_id"]]
        c = cls[p["study_id"]]
        rt = (p.get("route") or {})
        study_rows.append({
            "study_id": p["study_id"], "batch": p["batch"], "pmid": m["pmid"], "pmcid": m["pmcid"], "doi": m["doi"],
            "year": m["year"], "journal": m["journal"], "title": m["title"],
            "route_intended": rt.get("intended"), "route_in_vivo": rt.get("in_vivo"),
            "route_group": route_group(rt.get("intended") or rt.get("in_vivo")),
            "dosage_state": (p.get("relevance") or {}).get("dosage_state") or p.get("dosage_state"),
            "is_lc_formulation": (p.get("relevance") or {}).get("is_lc_formulation"),
            "handoff_scope": m["handoff_scope"], "system": p.get("system"),
            "n_formulations": nf[p["study_id"]], "n_phase_obs": nph[p["study_id"]], "n_rheology": nrh[p["study_id"]],
            "n_invivo": niv[p["study_id"]], "n_release_labels": sum(c.values()),
            "n_class_A": c["A"], "n_class_B": c["B"], "n_class_C": c["C"], "n_class_undetermined": c["undetermined"],
            "n_fig_release_points": fpts[p["study_id"]], "n_fig_phase_marks": marks[p["study_id"]],
            "dup_note": m.get("dup_note"),
        })
    write_csv(os.path.join(a.out, "studies.csv"), study_rows)
    write_csv(os.path.join(a.out, "dropped_duplicates.csv"),
              [{"dropped_study_id": k, "kept_study_id": v, "note": meta[k]["dup_note"]} for k, v in dropped.items()])

    allc = collections.Counter()
    for c in cls.values():
        allc.update(c)
    print(f"papers: PMC {len(pmc)} + handoff PDF {len(pdf)} - duplicates {len(dropped)} = {len(papers)}")
    print("dropped:", ", ".join(f"{k}(={v})" for k, v in dropped.items()))
    for l in flatten_summary:
        print("flatten:", l)
    print("release classes:", dict(allc))
    print("route groups:", dict(collections.Counter(r["route_group"] for r in study_rows).most_common()))
    print("fig tables:", {k: len(v) for k, v in figs.items()})
    print("out:", a.out)


if __name__ == "__main__":
    main()
