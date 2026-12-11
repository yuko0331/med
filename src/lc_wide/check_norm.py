"""组成换算结果的合理性检查（不依赖两个模型是否一致，专门抓"两边都错"）。

用法：python3 -I src/lc_wide/check_norm.py [--dir data/raw/wide/norm_v1] [--merged merged_norm.json]
检查（只看完整的处方）：
  reported_mismatch  标为 how=reported 的组分，wt% 和原始记录里同名组分的数值差 > 0.5
  precursor_wet      状态是 precursor，但水 > 40 wt%（前体一般含水很少）
  dispersion_dry     状态是 dispersion，但水 < 50 wt%
  no_lc_lipid        成液晶脂质和磷脂合计为 0（液晶制剂不该没有脂质；对照组除外）
  drug_heavy         药物 > 30 wt%
  pure_drug_control  药物 ≥ 99 wt% 的对照组（只记录，不算问题）
输出：<dir>/check_norm.csv，并打印各类计数。
"""
import argparse, collections, csv, json, os, re, sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from vocab import VOCAB  # noqa: E402


def num(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def norm_name(s):
    return re.sub(r"[^a-z0-9]", "", str(s or "").lower())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", default="data/raw/wide/norm_v1")
    ap.add_argument("--merged", default="merged_norm.json")
    a = ap.parse_args()
    d = json.load(open(os.path.join(a.dir, a.merged), encoding="utf-8"))
    rows = []
    for p in d["papers"]:
        pk = json.load(open(os.path.join(a.dir, "packets", f"{p['study_id']}.json"), encoding="utf-8"))
        raw = {f["label"]: f for f in pk["FORMULATIONS"]}
        for f in p["formulations"]:
            if not f.get("complete"):
                continue
            issues = []
            rc = {norm_name(k): num(v) for k, v in (raw.get(f["label"], {}).get("comp") or {}).items()}
            cls = collections.defaultdict(float)
            water = 0.0
            for c in f.get("components") or []:
                w = num(c.get("wt_pct")) or 0.0
                k = c.get("canonical")
                cl = VOCAB[k][0] if k in VOCAB else (c.get("class") or "polymer")
                cls[cl] += w
                if cl == "aqueous":
                    water += w
                if c.get("how") == "reported":
                    rv = rc.get(norm_name(c.get("raw")))
                    if rv is not None and abs(rv - w) > 0.5:
                        issues.append(f"reported_mismatch:{c.get('raw')} raw={rv} norm={w}")
            drug = sum(num(x.get("wt_pct")) or 0 for x in f.get("drugs") or [])
            st = f.get("state")
            if drug >= 99:                         # 纯药物对照（游离药物粉末等），不算问题
                rows.append({"study_id": p["study_id"], "label": f["label"], "conf": f.get("conf"), "state": st,
                             "issue": "pure_drug_control", "detail": "pure_drug_control"})
                continue
            if st == "precursor" and water > 40:
                issues.append(f"precursor_wet:water={round(water, 1)}")
            if st == "dispersion" and water < 50:
                issues.append(f"dispersion_dry:water={round(water, 1)}")
            if cls["lipid"] + cls["phospholipid"] == 0 and st not in ("solution", "suspension"):
                issues.append("no_lc_lipid")
            if drug > 30:
                issues.append(f"drug_heavy:{round(drug, 1)}")
            for i in issues:
                rows.append({"study_id": p["study_id"], "label": f["label"], "conf": f.get("conf"), "state": st,
                             "issue": i.split(":")[0], "detail": i})
    out = os.path.join(a.dir, "check_norm.csv")
    with open(out, "w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, ["study_id", "label", "conf", "state", "issue", "detail"])
        w.writeheader()
        w.writerows(rows)
    print("issues:", dict(collections.Counter(r["issue"] for r in rows)), "->", out)


if __name__ == "__main__":
    main()
