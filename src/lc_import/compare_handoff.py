"""把我们对交接包 PDF 的提取结果和交接数据库逐条对比：24 h 释放量、t50、档位、处方覆盖。

用法：python3 -I src/lc_import/compare_handoff.py <our_release_labels.csv> <handoff_dir> <out_dir>
  our_release_labels.csv：lc_flatten 对 PDF 批次的输出（pmid 列是交接包研究 ID）
  handoff_dir：handoff_import.py 的输出目录（release_q24.csv、release_t50.csv、release_class.csv、formulations.csv）
处方对应：同一篇里按标签归一化后精确匹配，再试唯一的包含匹配；对不上的单列。
同一处方往往有几个释放条件（介质、温度不同），两边条件不一定一一对应，所以 24 h 释放量取
"我们这边同一处方里和对方最接近的那条"来比，并报告差值分布；这是一致性的乐观估计，表里保留全部候选。
"""
import csv, json, os, re, sys, collections


def norm(s):
    s = str(s or "").lower().replace("α", "a").replace("β", "b").replace("–", "-")
    return re.sub(r"[^a-z0-9%.]", "", s)


def f(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


STOPW = {"load", "loaded", "loading", "drug", "with", "the", "and", "of", "formulation", "precursor", "gel", "lc", "llc"}


def toks(s):
    s = str(s or "").lower().replace("α", "a").replace("β", "b").replace("–", "-").replace("⋅", ".")
    words = re.findall(r"[a-z]+|\d+(?:\.\d+)?", s)
    out = {w for w in words if w not in STOPW}
    alpha = [w for w in re.findall(r"[a-z]+", s) if w not in STOPW]
    if len(alpha) >= 2:                                   # 多词名称加首字母缩写：methylene blue -> mb
        out.add("".join(w[0] for w in alpha))
        for i in range(len(alpha) - 1):
            out.add(alpha[i][0] + alpha[i + 1][0])
    return frozenset(out)


def label_match(their, ours):
    """their: 对方标签；ours: 我们同一篇的标签列表 → (匹配到的我们的标签列表, 方式)
    依次试：归一化后完全相同 → 词元集合相同（数字字母拆开，F2_SBF13 = F2_13SBF）→
    一边词元是另一边的子集且唯一（BRIJ80_load1 ⊂ BRIJ-80_NTX1；MB-8:2 ⊂ 8:2 methylene blue）→ 唯一包含"""
    t = norm(their)
    exact = [o for o in ours if norm(o) == t]
    if exact:
        return exact, "exact"
    tt = toks(their)
    same = [o for o in ours if toks(o) == tt]
    if same:
        return same, "tokens"
    if len(tt) >= 2:
        sub = [o for o in ours if tt <= toks(o) or (len(toks(o)) >= 2 and toks(o) <= tt)]
        if len(sub) > 1:                      # 多个时取重合词元最多的：F1_load12 对 F1_12mg/g 而不是 F1
            best = max(len(tt & toks(o)) for o in sub)
            sub = [o for o in sub if len(tt & toks(o)) == best]
        if len(sub) == 1:
            return sub, "subset"
    cont = [o for o in ours if t and norm(o) and (t in norm(o) or norm(o) in t) and min(len(t), len(norm(o))) >= 2]
    if len(cont) == 1:
        return cont, "contains"
    return [], "none"


def main():
    ours_p, hd, out = sys.argv[1:4]
    os.makedirs(out, exist_ok=True)
    ours = list(csv.DictReader(open(ours_p, encoding="utf-8-sig")))
    by_study = collections.defaultdict(list)
    for r in ours:
        by_study[r["pmid"]].append(r)
    q24 = list(csv.DictReader(open(os.path.join(hd, "release_q24.csv"), encoding="utf-8-sig")))
    t50 = list(csv.DictReader(open(os.path.join(hd, "release_t50.csv"), encoding="utf-8-sig")))
    forms = {r["formulation_id"]: r for r in csv.DictReader(open(os.path.join(hd, "formulations.csv"), encoding="utf-8-sig"))}

    def their_label(fid):
        return (forms.get(fid) or {}).get("label") or fid.split("::", 1)[-1]

    rows_q, rows_t = [], []
    for r in q24:
        y, lo, hi = f(r["y_point"]), f(r["y_lower"]), f(r["y_upper"])
        if y is None and lo is None and hi is None:
            continue
        lab = their_label(r["formulation_id"])
        cand = by_study.get(r["study_id"], [])
        m, how = label_match(lab, sorted({c["label"] for c in cand}))
        best = None
        for c in cand:
            if c["label"] not in m:
                continue
            est, clo, chi = f(c.get("q24_est")), f(c.get("q24_lb")), f(c.get("q24_ub"))
            ref = y if y is not None else ((lo or 0) + (hi if hi is not None else 100)) / 2
            d = abs(est - ref) if est is not None else None
            key = d if d is not None else 1e9
            if best is None or key < best[0]:
                best = (key, c, est, clo, chi, d)
        row = {"study_id": r["study_id"], "their_sample": r["sample_id"], "their_label": lab, "their_point": y,
               "their_lower": lo, "their_upper": hi, "their_type": r["label_type"], "match": how,
               "our_label": best[1]["label"] if best else None, "our_test": best[1]["test"] if best else None,
               "our_q24_est": best[2] if best else None, "our_q24_lb": best[3] if best else None,
               "our_q24_ub": best[4] if best else None, "abs_diff": round(best[5], 2) if best and best[5] is not None else None}
        if best and best[2] is not None:
            row["within_their_interval"] = (lo is None or best[2] >= lo - 2) and (hi is None or best[2] <= hi + 2)
        rows_q.append(row)
    for r in t50:
        lo, hi = f(r["lower_h"]), f(r["upper_h"])
        lab = their_label(r["formulation_id"])
        cand = by_study.get(r["study_id"], [])
        m, how = label_match(lab, sorted({c["label"] for c in cand}))
        ests = [(f(c.get("t50_h")), c) for c in cand if c["label"] in m]
        ok = [e for e in ests if e[0] is not None and (lo is None or e[0] >= lo * 0.9) and (hi is None or e[0] <= hi * 1.1)]
        # 对方右删失（到 X h 还没到 50%）、我们的曲线也没到 50%：两边一致
        cens = r["kind"] == "right_censored" and any(e[0] is None for e in ests)
        rows_t.append({"study_id": r["study_id"], "their_sample": r["sample_id"], "their_label": lab, "their_kind": r["kind"],
                       "their_lower_h": lo, "their_upper_h": hi, "match": how, "n_our_curves": len(ests),
                       "our_t50_values": "; ".join(f"{e[0]:g}" for e in ests if e[0] is not None),
                       "consistent": (bool(ok) or cens) if ests else None,
                       "how": "both_not_reached" if cens and not ok else ("in_bounds" if ok else None)})

    def wcsv(name, rows):
        if rows:
            keys = list(dict.fromkeys(k for r in rows for k in r))
            with open(os.path.join(out, name), "w", encoding="utf-8-sig", newline="") as fh:
                w = csv.DictWriter(fh, keys)
                w.writeheader()
                w.writerows(rows)
    wcsv("compare_q24.csv", rows_q)
    wcsv("compare_t50.csv", rows_t)
    # 汇总
    pts = [r for r in rows_q if r["their_point"] is not None]
    mt = [r for r in pts if r["match"] != "none"]
    dd = sorted(r["abs_diff"] for r in mt if r["abs_diff"] is not None)
    print(f"Q24 point values: {len(pts)}; label matched {len(mt)}; with our estimate {len(dd)}")
    if dd:
        print(f"  |diff| median {dd[len(dd)//2]:.1f}, p75 {dd[int(len(dd)*0.75)]:.1f}, p90 {dd[int(len(dd)*0.9)]:.1f}, "
              f"≤5: {sum(x <= 5 for x in dd)}, ≤10: {sum(x <= 10 for x in dd)}")
    iv = [r for r in rows_q if r["their_point"] is None and r["match"] != "none" and r.get("within_their_interval") is not None]
    print(f"Q24 interval-only: {sum(1 for r in rows_q if r['their_point'] is None)}; compared {len(iv)}; "
          f"our estimate inside their interval: {sum(1 for r in iv if r['within_their_interval'])}")
    tt = [r for r in rows_t if r["consistent"] is not None]
    print(f"t50: {len(rows_t)}; label matched with our curves {len(tt)}; consistent {sum(1 for r in tt if r['consistent'])} "
          f"(in bounds {sum(1 for r in tt if r.get('how') == 'in_bounds')}, both not reached {sum(1 for r in tt if r.get('how') == 'both_not_reached')})")
    print("label match:", dict(collections.Counter(r["match"] for r in rows_q)))


if __name__ == "__main__":
    main()
