"""把液晶凝胶提取 JSON（lc_extract_v0）拍平成 CSV，并按正文数值推断释放档位。

用法：
    python3 src/lc_flatten.py [--in data/raw/extraction/lc_pilot_v0.json]
                              [--out data/processed/lc_pilot] [--threshold 80] [--approx-tol 5]

释放档位（对应"24 h 内 / 一周内 / 更久"，阈值默认 80%，口径待药学确认）：
    A  24 h 内释放完：Q24 ≥ 阈值
    B  一周内释放完：Q24 < 阈值 且 Q168 ≥ 阈值
    C  一周以上：    Q168 < 阈值
累积释放曲线单调不减，所以早期时间点的下界、晚期时间点的上界都能用来夹出 Q24 / Q168。
只有正文给了数时才能推；没有数的写"待定"，等扒图。
不做单位换算：组成的归一化（比例 / µL / mM → 前体 wt%）要用分子量和密度，另写脚本。
"""

import argparse
import csv
import json
import os
from collections import Counter, defaultdict

OPS_LOWER = {"=", "≈", ">", "≥", "between"}
OPS_UPPER = {"=", "≈", "<", "≤", "between"}


def lower_of(p, tol):
    op = p["op"]
    if op not in OPS_LOWER:
        return None
    v = float(p["pct"])
    return v - p.get("tol", tol) if op == "≈" else v


def upper_of(p, tol):
    op = p["op"]
    if op not in OPS_UPPER:
        return None
    if op == "between":
        return float(p["pct_hi"])
    v = float(p["pct"])
    return v + p.get("tol", tol) if op == "≈" else v


def bounds(points, t, tol):
    """单调性夹逼：Q(t) ≥ 任一更早点的下界，Q(t) ≤ 任一更晚点的上界。"""
    lbs = [lower_of(p, tol) for p in points if p["t_h"] <= t]
    ubs = [upper_of(p, tol) for p in points if p["t_h"] >= t]
    lbs = [x for x in lbs if x is not None]
    ubs = [x for x in ubs if x is not None]
    return (max(lbs) if lbs else 0.0), (min(ubs) if ubs else 100.0)


def estimate(points, t):
    """Q(t) 的点估计：有该时间的点直接用，否则在前后两个点之间按时间线性插值；不外推。"""
    xs = sorted((p["t_h"], float(p["pct"])) for p in points if p["op"] in ("=", "≈") and p.get("pct") is not None)
    if not xs:
        return None
    for x, y in xs:
        if abs(x - t) <= max(0.02 * t, 0.05):
            return round(y, 1)
    before = [(x, y) for x, y in xs if x < t]
    after = [(x, y) for x, y in xs if x > t]
    if not before or not after:
        return None
    (x0, y0), (x1, y1) = before[-1], after[0]
    return round(y0 + (y1 - y0) * (t - x0) / (x1 - x0), 1)


def t50(points):
    """释放达到 50% 的时间（线性插值）；没到 50% 时返回 None。"""
    xs = sorted((p["t_h"], float(p["pct"])) for p in points if p["op"] in ("=", "≈") and p.get("pct") is not None)
    prev = (0.0, 0.0)
    for x, y in xs:
        if y >= 50:
            (x0, y0) = prev
            return round(x0 + (x - x0) * (50 - y0) / (y - y0), 2) if y != y0 else round(x, 2)
        prev = (x, y)
    return None


def classify(points, theta, tol):
    q24 = bounds(points, 24, tol)
    q168 = bounds(points, 168, tol)
    if not points:
        cls = "待定（需扒图）"
    elif q24[0] >= theta:
        cls = "A"
    elif q168[1] < theta:
        cls = "C"
    elif q24[1] < theta and q168[0] >= theta:
        cls = "B"
    else:
        cls = "待定（正文数值不够）"
    return q24, q168, cls


def fmt(x):
    if x is None:
        return ""
    if isinstance(x, float):
        return f"{x:g}"
    if isinstance(x, (list, dict)):
        return json.dumps(x, ensure_ascii=False)
    return str(x)


def write_csv(path, header, rows):
    # utf-8-sig：Excel 打开中文不乱码
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(header)
        for r in rows:
            w.writerow([fmt(r.get(h)) for h in header])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--in", dest="inp", default="data/raw/extraction/lc_pilot_v0.json")
    ap.add_argument("--out", default="data/processed/lc_pilot")
    ap.add_argument("--threshold", type=float, default=80.0)
    ap.add_argument("--approx-tol", type=float, default=5.0,
                    help="原文写 about / ≈ 时，上下各放宽的百分点")
    a = ap.parse_args()

    d = json.load(open(a.inp, encoding="utf-8"))
    os.makedirs(a.out, exist_ok=True)

    forms, comps, phases, rheo, tests, pts, labels, invivo, avail, perm = ([] for _ in range(10))

    for p in d["papers"]:
        pmid = p["pmid"]
        drug = (p.get("drug") or {})
        for f in p.get("formulations", []):
            comp = f.get("comp") or {}
            forms.append({
                "pmid": pmid, "label": f["label"], "system": p.get("system"), "conf": f.get("conf"),
                "comp_alt": f.get("comp_alt"),
                "dosage_state": p.get("dosage_state"), "drug": drug.get("name"),
                "drug_loading_raw": drug.get("loading_raw"),
                "drug_loaded": f.get("drug_loaded", drug != {}),
                "comp_unit": p.get("comp_unit"),
                "composition": "; ".join(f"{k}={fmt(v)}" for k, v in comp.items()),
                "extra": "; ".join(f"{k}={v}" for k, v in f.get("extra", {}).items())
                         or f.get("lipid_raw") or p.get("solvent_raw"),
                "note": f.get("note"),
            })
            for k, v in comp.items():
                comps.append({"pmid": pmid, "label": f["label"], "component": k,
                              "value": v, "basis": p.get("comp_unit")})

        for x in p.get("phase", []):
            phases.append({"pmid": pmid, **x})
        for x in p.get("rheology", []):
            rheo.append({"pmid": pmid, **x})

        n_pts = 0
        cls_counter = Counter()
        for t in p.get("release", []):
            t_labels = list(dict.fromkeys(list(t.get("labels") or []) + [q["label"] for q in t.get("points", [])]))
            tests.append({"pmid": pmid, "n_labels": len(t_labels),
                          **{k: v for k, v in t.items() if k not in ("points", "kinetics")}, "labels": t_labels})
            by_label = defaultdict(list)
            n_conflict = Counter()
            for q in t.get("points", []):
                pts.append({"pmid": pmid, "test": t.get("test"), **q})
                n_pts += 1
                if q.get("conf") in ("conflict", "superseded_by_figure"):   # 两模型不一致 / 被图取代的正文点不参与判档
                    n_conflict[q["label"]] += 1
                    continue
                if q.get("dup_of_text"):            # 正文已有同一时间的数值：扒图点只用于估算误差
                    continue
                by_label[q["label"]].append(q)
            for lab in t_labels:
                q24, q168, cls = classify(by_label.get(lab, []), a.threshold, a.approx_tol)
                note = ""
                if t.get("duration_h") is not None and t["duration_h"] < 24:
                    note = f"实验只做到 {t['duration_h']} h"
                if n_conflict[lab]:
                    note = (note + "；" if note else "") + f"{n_conflict[lab]} 个点两模型不一致，未用于判档"
                used = by_label.get(lab, [])
                labels.append({"pmid": pmid, "test": t.get("test"), "label": lab,
                               "q24_lb": q24[0], "q24_ub": q24[1],
                               "q168_lb": q168[0], "q168_ub": q168[1],
                               "release_class": cls,
                               "q24_est": estimate(used, 24), "q168_est": estimate(used, 168), "t50_h": t50(used),
                               "n_text_pts": sum(1 for q in used if not q.get("digitized")),
                               "n_fig_pts": sum(1 for q in used if q.get("digitized")),
                               "medium": t.get("medium"),
                               "apparatus": t.get("apparatus"), "note": note})
                cls_counter[cls[0] if cls[0] in "ABC" else "待定"] += 1

        for g in p.get("invivo", []):
            for m in g.get("metrics", []):
                invivo.append({"pmid": pmid, "label": g["label"],
                               "is_control": g.get("is_control", False),
                               "species": g.get("species"), "route": g.get("route"),
                               "dose_raw": g.get("dose_raw"), "metric": m["name"],
                               "value": m.get("value"), "sd": m.get("sd"), "unit": m.get("unit"),
                               "sampling_h": g.get("sampling_h") or g.get("sampling_raw"),
                               "conf": m.get("conf"), "alt": m.get("alt"),
                               "note": g.get("note") or m.get("note"), "src": g.get("src")})
        for x in p.get("permeation", []):
            perm.append({"pmid": pmid, **x})

        avail.append({
            "pmid": pmid, "doi": p.get("doi"), "system": p.get("system"),
            "dosage_state": p.get("dosage_state"),
            "in_vivo_route": (p.get("route") or {}).get("in_vivo"),
            "n_formulations": len(p.get("formulations", [])),
            "n_phase_obs": len(p.get("phase", [])),
            "n_rheology": len(p.get("rheology", [])),
            "n_release_curves": sum(len(t["labels"]) for t in p.get("release", [])),
            "n_release_text_points": n_pts,
            "release_class_counts": dict(cls_counter),
            "n_invivo_groups": len(p.get("invivo", [])),
            "figures_to_digitize": len(p.get("digitize", [])),
        })

    write_csv(os.path.join(a.out, "formulations.csv"),
              ["pmid", "label", "conf", "system", "dosage_state", "drug", "drug_loading_raw",
               "drug_loaded", "comp_unit", "composition", "comp_alt", "extra", "note"], forms)
    write_csv(os.path.join(a.out, "components_long.csv"),
              ["pmid", "label", "component", "value", "basis"], comps)
    write_csv(os.path.join(a.out, "phase.csv"),
              ["pmid", "label", "conf", "state", "with_drug", "phase", "phase_alt", "spacing_nm",
               "spacing_type", "spacing_raw", "method", "src"], phases)
    write_csv(os.path.join(a.out, "rheology.csv"),
              ["pmid", "label", "conf", "sample", "test", "value", "alt", "sd", "unit", "cond", "src"], rheo)
    if perm:
        write_csv(os.path.join(a.out, "permeation.csv"),
                  ["pmid", "label", "membrane", "metric", "value", "sd", "unit", "src"], perm)
    write_csv(os.path.join(a.out, "release_tests.csv"),
              ["pmid", "test", "n_labels", "labels", "apparatus", "mwco_kda", "sample", "medium",
               "volume_ml", "temp_c", "agitation", "replacement", "duration_h", "sampling_h",
               "figure"], tests)
    write_csv(os.path.join(a.out, "release_points_text.csv"),
              ["pmid", "test", "label", "conf", "t_h", "op", "pct", "pct_hi", "sd", "alt", "src",
               "digitized", "tol", "dup_of_text"], pts)
    write_csv(os.path.join(a.out, "release_labels.csv"),
              ["pmid", "test", "label", "q24_lb", "q24_ub", "q168_lb", "q168_ub",
               "release_class", "q24_est", "q168_est", "t50_h", "n_text_pts", "n_fig_pts", "medium",
               "apparatus", "note"], labels)
    write_csv(os.path.join(a.out, "invivo.csv"),
              ["pmid", "label", "is_control", "species", "route", "dose_raw", "metric",
               "value", "sd", "unit", "conf", "alt", "sampling_h", "note", "src"], invivo)
    write_csv(os.path.join(a.out, "availability.csv"),
              ["pmid", "doi", "system", "dosage_state", "in_vivo_route", "n_formulations",
               "n_phase_obs", "n_rheology", "n_release_curves", "n_release_text_points",
               "release_class_counts", "n_invivo_groups", "figures_to_digitize"], avail)

    tot = Counter(r["release_class"] for r in labels)
    print(f"文献 {len(d['papers'])} 篇 | 处方 {len(forms)} | 相态观测 {len(phases)} | "
          f"流变 {len(rheo)} | 释放曲线 {len(labels)} | 正文释放数值 {len(pts)} | "
          f"体内指标 {len(invivo)}")
    print(f"释放档位（阈值 {a.threshold:g}%）：" +
          "，".join(f"{k} {v}" for k, v in sorted(tot.items())))
    print(f"输出：{a.out}/")


if __name__ == "__main__":
    main()
