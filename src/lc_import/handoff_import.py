"""把交接包（注射型液晶项目 v1.3）的 SQLite 数据库导成我们的表格式，作为一个独立来源保留。

用法：python3 -I src/lc_import/handoff_import.py <LLC分析数据库.sqlite> <统一Q24与t50对应表.json> \
          <lc_all_routes_records.csv> <out_dir>
只读打开数据库，不改原值、不补缺失。输出（utf-8-sig CSV）：
  studies.csv          67 篇：DOI、PMID（按 DOI 对我们的检索记录）、范围、审核状态
  formulations.csv     304 个处方：药物、载药量（保留分母说明）、相态原报、组成 JSON
  components_long.csv  处方组成长表：组分、数值、单位、基准（载体基准 / 最终质量基准）、角色
  release_q24.csv      292 个 24 h 释放候选：点值 / 区间、是否图读、释放条件、能否进分析
  release_t50.csv      170 个 t50 候选：区间删失 / 右删失
  release_class.csv    按释放条件把 Q24 和 t50 合起来，按我们的 80% 规则判档（只判得出 A 和 C）
  pk.csv               PK 参数（按实验条件逐参数一行）
  physical.csv         1752 条结构 / 物性记录（相态、晶格常数、黏度等）
判档规则（和 lc_flatten 一致的单调性夹逼）：
  A：Q24 下界 ≥ 80
  C：t50 下界 ≥ 168 h（即 7 d 时还不到 50%，必然 < 80%）
  B 需要 7 d 释放量 ≥ 80%，交接数据里没有 7 d 终点，判不出
"""
import csv, json, os, re, sqlite3, sys


def nd(x):
    x = (x or "").strip().lower()
    return re.sub(r"^https?://(dx\.)?doi\.org/", "", x)


def wcsv(path, rows):
    if not rows:
        return
    keys = list(dict.fromkeys(k for r in rows for k in r))
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, keys)
        w.writeheader()
        for r in rows:
            w.writerow({k: (json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else v) for k, v in r.items()})


def main():
    db, pair_p, recs_p, out = sys.argv[1:5]
    os.makedirs(out, exist_ok=True)
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    cur = con.cursor()
    rows = lambda t: [json.loads(r) for (r,) in cur.execute(f'select raw_json from "{t}"')]

    pmid_by_doi = {}
    for r in csv.DictReader(open(recs_p, encoding="utf-8-sig")):
        if r.get("doi"):
            pmid_by_doi[nd(r["doi"])] = r["pmid"]

    S = rows("study_catalog")
    F = rows("formulation_catalog")
    Q = rows("q24_samples")
    T = rows("t50_samples")
    PK = rows("pk_experiment_samples")
    PH = rows("physical_measurements")
    pairs = json.load(open(pair_p, encoding="utf-8"))

    cnt = lambda L, sid: sum(1 for x in L if x.get("study_id") == sid)
    studies = [{"study_id": s["study_id"], "doi": nd(s["doi"]), "pmid": pmid_by_doi.get(nd(s["doi"])),
                "title": s["title"], "scope": s.get("scope"), "review_status": s.get("review_status"),
                "pdf": os.path.basename(s.get("pdf_path") or ""), "pdf_pages": s.get("pdf_pages"),
                "n_formulations": cnt(F, s["study_id"]), "n_q24": cnt(Q, s["study_id"]), "n_t50": cnt(T, s["study_id"]),
                "n_pk": cnt(PK, s["study_id"]), "n_physical": cnt(PH, s["study_id"])} for s in S]

    forms, comps = [], []
    for f in F:
        forms.append({"formulation_id": f["formulation_id"], "study_id": f["study_id"], "label": f.get("source_label"),
                      "drug": f.get("drug_name_as_reported"), "drug_form": f.get("drug_form"),
                      "drug_load_value": f.get("drug_load_value"), "drug_load_unit": f.get("drug_load_unit"),
                      "drug_load_basis": f.get("drug_load_basis"),
                      "reviewed_drug_loaded_wt_pct": f.get("reviewed_drug_loaded_wt_pct"),
                      "phase_as_reported": f.get("phase_as_reported"), "analysis_tier": f.get("analysis_tier"),
                      "training_ready": f.get("training_ready"), "qc_flags": f.get("qc_flags"),
                      "composition_source": f.get("composition_source"), "composition": f.get("composition")})
        for c in f.get("composition") or []:
            comps.append({"formulation_id": f["formulation_id"], "study_id": f["study_id"], "component": c.get("name"),
                          "value": c.get("value"), "unit": c.get("unit"), "basis": c.get("basis"), "role": c.get("role"),
                          "value_status": c.get("value_status")})

    q24 = []
    for q in Q:
        lo, hi = q.get("y_lower"), q.get("y_upper")
        q24.append({"sample_id": q["sample_id"], "formulation_id": q["formulation_id"], "study_id": q["study_id"],
                    "drug": q.get("drug_identity"), "time_h": q.get("time_h"), "y_point": q.get("y_point"),
                    "y_lower": lo, "y_upper": hi, "label_type": q.get("label_type"),
                    "figure_read": "graphical" in str(q.get("label_type") or ""),
                    "point_ready": q.get("analysis_ready_point"), "interval_ready": q.get("analysis_ready_interval"),
                    "release_pH": q.get("release_pH"), "release_temp_c": q.get("release_temperature_C"),
                    "release_method": q.get("release_method"), "method_verbatim": q.get("release_method_verbatim"),
                    "medium": q.get("release_medium_verbatim"), "volume_ml": q.get("medium_volume_mL"),
                    "sd": q.get("experimental_SD"), "n": q.get("experimental_n"), "source_locator": q.get("source_locator"),
                    "matrix": q.get("matrix_materials"), "solvents": q.get("solvent_types"), "modifiers": q.get("modifier_types"),
                    "exclusion_reasons": q.get("exclusion_reasons"), "independent_verification": q.get("independent_verification")})

    t50 = []
    for t in T:
        rc = t.get("release_conditions") or {}
        t50.append({"sample_id": t["sample_id"], "formulation_id": t["formulation_id"], "study_id": t["study_id"],
                    "drug": t.get("drug_identity"), "kind": t.get("target_kind"), "lower_h": t.get("lower_bound_h"),
                    "upper_h": t.get("upper_bound_h"), "point_h": t.get("point_h"),
                    "strict_ready": t.get("strict_audited_censoring_ready"),
                    "conservative_ready": t.get("conservative_conflict_sensitivity_ready"),
                    "method": rc.get("method"), "medium": rc.get("medium"), "pH": rc.get("pH"),
                    "temp_c": rc.get("temperature_C"), "duration_h": rc.get("duration_h"), "source": rc.get("source"),
                    "notes": t.get("notes")})

    cls_rows = []
    for p in pairs:
        q, t = p.get("Q24_record") or {}, p.get("t50_record") or {}
        lo = q.get("y_lower")
        hi = q.get("y_upper")
        t_lo = t.get("lower_bound_h")
        cls = "待定"
        if lo is not None and lo >= 80:
            cls = "A"
        elif t_lo is not None and t_lo >= 168:
            cls = "C"
        cls_rows.append({"sample_id": p["sample_id"], "formulation_id": p["formulation_id"], "study_id": p["study_id"],
                         "available": p.get("available_targets"), "q24_point": q.get("y_point"), "q24_lower": lo,
                         "q24_upper": hi, "q24_label_type": q.get("label_type"), "t50_kind": t.get("target_kind"),
                         "t50_lower_h": t_lo, "t50_upper_h": t.get("upper_bound_h"), "release_class": cls})

    pk = []
    for s in PK:
        for name, v in (s.get("parameters") or {}).items():
            if not isinstance(v, dict):
                continue
            pk.append({"pk_sample_id": s["pk_sample_id"], "formulation_id": s["formulation_id"], "study_id": s["study_id"],
                       "drug": s.get("drug_identity"), "species": s.get("species"), "route": s.get("route_verbatim"),
                       "dose": s.get("dose"), "dose_unit": s.get("dose_unit"), "n": s.get("n"),
                       "observation_h": s.get("observation_duration_h"), "parameter": name, "value": v.get("value"),
                       "unit": v.get("unit"), "sd": v.get("sd"), "source_locator": v.get("source_locator"),
                       "eligible": (s.get("endpoint_exploration_eligibility") or {}).get(name)
                       if isinstance(s.get("endpoint_exploration_eligibility"), dict) else None})

    phys = []
    for m in PH:
        sr = m.get("source_record") or {}
        phys.append({"characterization_id": m["characterization_id"], "formulation_id": m["formulation_id"],
                     "study_id": m["study_id"], "state_id": m.get("state_id"), "parameter": m.get("parameter_family"),
                     "parameter_as_reported": m.get("parameter_as_reported"), "value": m.get("normalized_value"),
                     "unit": m.get("normalized_unit"), "sd": m.get("normalized_sd"), "raw_value": sr.get("value"),
                     "raw_unit": sr.get("unit"), "sample_state": sr.get("sample_state"),
                     "evidence_kind": m.get("evidence_kind"), "unit_harmonized": m.get("unit_harmonized"),
                     "source_locator": sr.get("source_locator")})

    for name, rr in (("studies", studies), ("formulations", forms), ("components_long", comps), ("release_q24", q24),
                     ("release_t50", t50), ("release_class", cls_rows), ("pk", pk), ("physical", phys)):
        wcsv(os.path.join(out, f"{name}.csv"), rr)
    import collections
    print(f"studies {len(studies)} (PMID matched {sum(1 for s in studies if s['pmid'])}); formulations {len(forms)}; "
          f"components {len(comps)}; Q24 {len(q24)} (point-ready {sum(1 for q in q24 if q['point_ready'])}, "
          f"interval-ready {sum(1 for q in q24 if q['interval_ready'])}); t50 {len(t50)}; PK params {len(pk)}; "
          f"physical {len(phys)}")
    print("release class (80%):", dict(collections.Counter(r["release_class"] for r in cls_rows)))


if __name__ == "__main__":
    main()
