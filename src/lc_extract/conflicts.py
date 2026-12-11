"""列出合并结果里两个模型不一致的条目，并附原文片段，方便逐条裁定。

用法：python3 -I src/lc_extract/conflicts.py merged.json data/fulltext/pmc_md [--max 400] [--out conflicts.tsv]
每条冲突输出：pmid、类别、标签、codex 值、agy 值、出处，以及原文里同时出现标签 / 数值的一小段。
"""
import argparse, csv, json, os, re


def snippet(text, label, values, width=160):
    keys = [str(v) for v in values if v not in (None, "")]
    lab = re.escape(str(label))
    for k in keys:
        m = re.search(re.escape(k), text)
        if m:
            s = max(0, m.start() - width)
            return text[s:m.end() + width].replace("\n", " ")
    m = re.search(lab, text, re.I)
    if m:
        s = max(0, m.start() - width)
        return text[s:m.end() + width].replace("\n", " ")
    return ""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("merged")
    ap.add_argument("md_dir")
    ap.add_argument("--max", type=int, default=400)
    ap.add_argument("--out")
    a = ap.parse_args()
    d = json.load(open(a.merged, encoding="utf-8"))
    rows = []
    for p in d["papers"]:
        pmid = p["pmid"]
        mdp = os.path.join(a.md_dir, f"{pmid}.md")
        text = open(mdp, encoding="utf-8").read() if os.path.exists(mdp) else ""
        for f in p.get("formulations", []):
            if f.get("conf") == "conflict":
                rows.append([pmid, "composition", f["label"], json.dumps(f.get("comp"), ensure_ascii=False),
                             json.dumps(f.get("comp_alt"), ensure_ascii=False), f.get("src"),
                             snippet(text, f["label"], list((f.get("comp") or {}).values())[:2])])
        for x in p.get("phase", []):
            if x.get("conf") == "conflict":
                rows.append([pmid, "phase", x["label"], x.get("phase"), json.dumps(x.get("phase_alt"), ensure_ascii=False),
                             x.get("src"), snippet(text, x["label"], [x.get("phase")])])
        for t in p.get("release", []):
            for q in t.get("points", []):
                if q.get("conf") == "conflict":
                    alt = q.get("alt") or {}
                    rows.append([pmid, f"release@{q.get('t_h')}h", q["label"], f"{q.get('op')} {q.get('pct')}",
                                 f"{alt.get('op')} {alt.get('pct')}", q.get("src"),
                                 snippet(text, q["label"], [q.get("pct"), alt.get("pct")])])
        for g in p.get("invivo", []):
            for m in g.get("metrics", []):
                if m.get("conf") == "conflict":
                    rows.append([pmid, f"invivo:{m.get('name')}", g["label"], m.get("value"), m.get("alt"), g.get("src"),
                                 snippet(text, g["label"], [m.get("value"), m.get("alt")])])
        for r in p.get("rheology", []):
            if r.get("conf") == "conflict":
                rows.append([pmid, f"rheology:{r.get('test')}", r["label"], r.get("value"), r.get("alt"), r.get("src"),
                             snippet(text, r["label"], [r.get("value"), r.get("alt")])])
    header = ["pmid", "item", "label", "codex", "agy", "src", "context"]
    if a.out:
        with open(a.out, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f)
            w.writerow(header)
            w.writerows(rows)
    print(f"conflicts: {len(rows)}")
    for r in rows[:a.max]:
        print(" | ".join(str(x)[:140] for x in r[:6]))
        if r[6]:
            print("    ↳", r[6][:330])


if __name__ == "__main__":
    main()
