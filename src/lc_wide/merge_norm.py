"""比对两个模型的组成换算结果（run_norm.py 的输出），合并成一份，列出冲突待裁定。

用法：python3 -I src/lc_wide/merge_norm.py [--dir data/raw/wide/norm_v1] [--out data/raw/wide/norm_v1/merged_norm.json]
逐个处方比：
  both        两边都完整，所有组分（含药物合计）相差都在容差内 → 取平均
  both_class  组分名不同（PC / SPC、other:x / other:y），但"其他"组分数值一一对得上，或按类别汇总后在容差内 → 取 codex 的名字和数值
  conflict    两边都完整但数值对不上 → 暂取 codex，列入冲突表，等 adjudicate_norm.py 裁定
  single:X    只有一边完整 → 取完整的那边
  incomplete  两边都不完整 → 取组分多的那边，标不完整
容差：每个组分 |差| ≤ max(1.0, 3% × 数值) wt%。
投药量按 (实验, 标签) 比，相差 ≤ 5% 算一致。
"""
import argparse, json, os, re, sys, collections

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from vocab import VOCAB  # noqa: E402

CANON = {k.lower(): k for k in VOCAB}


def canon(name):
    n = str(name or "").strip()
    if n.lower().startswith("other:"):
        return "other:" + re.sub(r"[^a-z0-9]", "", n.split(":", 1)[1].lower())
    return CANON.get(n.lower(), n)


def agree_naming(va, vb):
    """已知组分按名对齐比；"other:" 组分两边叫法常不同，只比数值（排序后逐个比）"""
    ka = {k: v for k, v in va.items() if not k.startswith("other:")}
    kb = {k: v for k, v in vb.items() if not k.startswith("other:")}
    oa = sorted(v for k, v in va.items() if k.startswith("other:"))
    ob = sorted(v for k, v in vb.items() if k.startswith("other:"))
    return agree(ka, kb)[0] and len(oa) == len(ob) and all(close(x, y) for x, y in zip(oa, ob))


def cls_of(c):
    v = VOCAB.get(c["canonical"])
    return v[0] if v else (c.get("class") or "polymer")


def num(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def vector(f):
    """组分 → wt%（同名合并），药物合计记为 drug_total"""
    v = collections.defaultdict(float)
    for c in f.get("components") or []:
        w = num(c.get("wt_pct"))
        if w is not None:
            v[canon(c.get("canonical"))] += w
    d = [num(x.get("wt_pct")) for x in f.get("drugs") or []]
    if any(x is not None for x in d):
        v["drug_total"] = sum(x for x in d if x is not None)
    return dict(v)


def class_vector(f):
    v = collections.defaultdict(float)
    for c in f.get("components") or []:
        w = num(c.get("wt_pct"))
        if w is not None:
            v[cls_of({**c, "canonical": canon(c.get("canonical"))})] += w
    d = [num(x.get("wt_pct")) for x in f.get("drugs") or []]
    if any(x is not None for x in d):
        v["drug"] = sum(x for x in d if x is not None)
    return dict(v)


def close(a, b):
    return abs(a - b) <= max(1.0, 0.03 * max(abs(a), abs(b)))


def agree(va, vb):
    keys = set(va) | set(vb)
    return all(close(va.get(k, 0.0), vb.get(k, 0.0)) for k in keys), \
        max((abs(va.get(k, 0.0) - vb.get(k, 0.0)) for k in keys), default=0.0)


def is_complete(f):
    if not f.get("complete"):
        return False
    s = sum(vector(f).values())
    return abs(s - 100) <= 1.0


def mean_components(fa, fb):
    """两边一致时取平均：按统一名对齐，名字用 codex 的"""
    va, vb = vector(fa), vector(fb)
    out = []
    for c in fa.get("components") or []:
        k = canon(c.get("canonical"))
        out.append({**c, "canonical": k, "wt_pct": round((va.get(k, 0.0) + vb.get(k, 0.0)) / 2, 3) if k in vb else c.get("wt_pct")})
    seen = {canon(c.get("canonical")) for c in fa.get("components") or []}
    for c in fb.get("components") or []:          # 只在 agy 里出现的小组分（< 容差）也带上
        k = canon(c.get("canonical"))
        if k not in seen:
            out.append({**c, "canonical": k, "wt_pct": round(vb[k] / 2, 3), "only_in": "agy"})
    return out


def merge_drugs(fa, fb):
    da, db = fa.get("drugs") or [], fb.get("drugs") or []
    if not db:
        return da
    if not da:
        return db
    ta, tb = sum(num(x.get("wt_pct")) or 0 for x in da), sum(num(x.get("wt_pct")) or 0 for x in db)
    if len(da) == 1 and len(db) == 1:
        return [{**da[0], "wt_pct": round((ta + tb) / 2, 4)}]
    return da


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", default="data/raw/wide/norm_v1")
    ap.add_argument("--out", default=None)
    ap.add_argument("--prefer", default="_v1b", help="同一篇有第二轮结果（<model><后缀>/）时优先用它")
    a = ap.parse_args()
    out_p = a.out or os.path.join(a.dir, "merged_norm.json")
    ids = [l.strip() for l in open(os.path.join(a.dir, "ids_all.txt")) if l.strip()]
    stats, dstats = collections.Counter(), collections.Counter()
    papers, conflicts = [], []
    for sid in ids:
        def pick(m):
            p2 = os.path.join(a.dir, m + a.prefer, f"{sid}.json")
            return p2 if a.prefer and os.path.exists(p2) else os.path.join(a.dir, m, f"{sid}.json")
        pa, pb = pick("codex"), pick("agy")
        A = json.load(open(pa, encoding="utf-8")) if os.path.exists(pa) else None
        B = json.load(open(pb, encoding="utf-8")) if os.path.exists(pb) else None
        pk = json.load(open(os.path.join(a.dir, "packets", f"{sid}.json"), encoding="utf-8"))
        labels = [f["label"] for f in pk["FORMULATIONS"]] + pk["RELEASE_ONLY_LABELS"]
        fa = {f.get("label"): f for f in (A or {}).get("formulations", [])}
        fb = {f.get("label"): f for f in (B or {}).get("formulations", [])}
        forms = []
        for lab in labels:
            x, y = fa.get(lab), fb.get(lab)
            rec = {"label": lab}
            if x is None and y is None:
                rec.update({"conf": "missing", "complete": False, "components": [], "drugs": []})
            elif x is None or y is None:
                f, m = (x, "codex") if x else (y, "agy")
                rec.update({**f, "label": lab, "conf": f"single:{m}" if is_complete(f) else "incomplete", "source": m})
            else:
                ca, cb = is_complete(x), is_complete(y)
                if ca and cb:
                    ok, dmax = agree(vector(x), vector(y))
                    if ok:
                        rec.update({**x, "label": lab, "components": mean_components(x, y), "drugs": merge_drugs(x, y),
                                    "conf": "both", "max_diff": round(dmax, 3)})
                    elif agree_naming(vector(x), vector(y)) or agree(class_vector(x), class_vector(y))[0]:
                        rec.update({**x, "label": lab, "conf": "both_class", "max_diff": round(dmax, 3),
                                    "names_agy": sorted(vector(y))})
                    else:
                        rec.update({**x, "label": lab, "conf": "conflict", "max_diff": round(dmax, 3), "alt_agy": y})
                        conflicts.append({"study_id": sid, "label": lab, "max_diff": round(dmax, 2),
                                          "codex": vector(x), "agy": vector(y),
                                          "notes_codex": x.get("notes"), "notes_agy": y.get("notes")})
                elif ca or cb:
                    f, m = (x, "codex") if ca else (y, "agy")
                    rec.update({**f, "label": lab, "conf": f"single:{m}", "source": m,
                                "other_incomplete": (y if ca else x).get("notes")})
                else:
                    f, m = (x, "codex") if len(vector(x)) >= len(vector(y)) else (y, "agy")
                    rec.update({**f, "label": lab, "conf": "incomplete", "source": m})
                if x.get("state") != y.get("state"):
                    rec["state_agy"] = y.get("state")
            stats[rec["conf"]] += 1
            forms.append(rec)
        # 投药量
        da = {(d.get("test"), d.get("label")): d for d in (A or {}).get("doses", []) if num(d.get("dose_mg")) is not None}
        db = {(d.get("test"), d.get("label")): d for d in (B or {}).get("doses", []) if num(d.get("dose_mg")) is not None}
        doses = []
        for k in sorted(set(da) | set(db), key=str):
            x, y = da.get(k), db.get(k)
            if x and y:
                ok = abs(num(x["dose_mg"]) - num(y["dose_mg"])) <= 0.05 * max(num(x["dose_mg"]), num(y["dose_mg"]))
                area_ok = (num(x.get("area_cm2")) == num(y.get("area_cm2"))) or not (x.get("area_cm2") or y.get("area_cm2"))
                rec = {**x, "conf": "both" if ok and area_ok else "conflict", "alt_agy": None if ok and area_ok else y}
            else:
                rec = {**(x or y), "conf": "single:codex" if x else "single:agy"}
            dstats[rec["conf"]] += 1
            doses.append(rec)
        papers.append({"study_id": sid, "formulations": forms, "doses": doses,
                       "flags": {"codex": (A or {}).get("flags"), "agy": (B or {}).get("flags")},
                       "models": [m for m, R in (("codex", A), ("agy", B)) if R]})
    json.dump({"schema": "lc_norm_v1_merged", "papers": papers}, open(out_p, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    cp = os.path.join(os.path.dirname(out_p), "conflicts_norm.json")
    json.dump(conflicts, open(cp, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("formulations:", dict(stats))
    print("doses:", dict(dstats))
    print(f"conflicts: {len(conflicts)} -> {cp}")


if __name__ == "__main__":
    main()
