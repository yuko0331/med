"""对 merge.py 合并后仍是 conflict 的条目做最终裁定，输出裁定后的数据和裁定日志。

用法：python3 -I src/lc_extract/adjudicate.py merged.json out.json log.tsv
裁定依据：Claude 逐条对照原文片段（conflicts.py 输出）。两类：
  1. 通用规则：流变里一边是定性描述、一边是数值，或者同一个 "other" 键下记的是不同的量 → complementary，两条都保留
  2. 逐条决定（MANUAL）：对照原文后写死在下面，每条附理由
"""
import json, sys

MANUAL = {
    # (pmid, 类别, 标签): (动作, 内容, 理由)
    ("32935235", "composition", "PHY + delamanid"): (
        "set_comp", {"comp": {"phytantriol": 100}, "extra": {"delamanid": "drug:lipid 1:10 w/w"}},
        "同一处方两种写法：codex 记药脂比 1:10 的份数，agy 记载体 100%；统一为载体 100% + 药脂比"),
    ("32935235", "composition", "SA + delamanid"): (
        "set_comp", {"comp": {"selachyl alcohol": 100}, "extra": {"delamanid": "drug:lipid 1:10 w/w"}},
        "同上"),
    ("33668475", "phase", "M1"): (
        "accept", None, "W/O 微乳：codex 记 L2，agy 记各向同性（另有一条稀释后的 Lα），两者相容"),
    ("33668475", "phase", "M2"): (
        "accept", None, "同上"),
    ("37631245", "composition", "GMO_L70.2"): (
        "set_comp", {"comp": {"GMO": 70.2}, "extra": {"water": "phi_lipid measured 70.2% w/w; nominal water 30 or 45% w/w per Table 1 caption"}},
        "Table 1 给的是实测脂质分数 φlipid；codex 把它和名义含水量相加（合计 >100），agy 只记了 GMO 100。保留实测 φlipid，含水量待脚本按 100−φ 算"),
    ("37631245", "composition", "GMO_L64.0"): (
        "set_comp", {"comp": {"GMO": 64.0}, "extra": {"water": "phi_lipid measured 64.0% w/w; nominal water 30 or 45% w/w per Table 1 caption"}},
        "同上"),
    ("42860573", "rheology", "MLO100SE0"): (
        "complementary", None, "原文：流动点比其他处方平均高 4.4 倍；agy 的 3.9 倍是和 MLO70SE30 单独比，两条都对"),
}

# 释放点：(pmid, 实验名, 标签, 时间 h) -> (取哪个模型, 理由)。别名配对（aliases.py）后才出现的冲突
RELEASE = {
    ("34547899", "MO cubosome release in PBS", "MO_CZH_cub_F1", 24.0): (
        "agy", "原文 'Only 50% of CZH had been released by 24 h' 是整数约数，记 ≈；图 7C 在 PBS 中 24 h 约 46.8%"),
    ("34547899", "MO cubosome release in PBS", "MO_CZH_cub_F1", 48.0): (
        "agy", "codex 用了'所有样品 48 h 内完全释放'的笼统说法；图 7C 里 CZH 在 PBS 中 48 h 约 77.3%，与 agy 的 ≈75 一致"),
    ("34547899", "MO cubosome release in SNF", "MO_CZH_cub_F1", 48.0): (
        "codex", "图 7C 里 CZH 在 SNF 中 48 h 到 100%；agy 的 ≈75 来自细胞实验那段'约 50–75%'的推测，放错了介质"),
    ("34547899", "MO cubosome release in FaSSGF", "MO_CZH_cub_F1", 48.0): (
        "codex", "图 7C 里 CZH 在 FaSSGF 中 48 h 到 100%；agy 的 ≈75 同上，放错了介质"),
}


def main():
    src, dst, logp = sys.argv[1:4]
    d = json.load(open(src, encoding="utf-8"))
    log = []
    for p in d["papers"]:
        pmid = p["pmid"]
        for f in p.get("formulations", []):
            if f.get("conf") == "conflict":
                key = (pmid, "composition", f["label"])
                if key in MANUAL:
                    act, val, why = MANUAL[key]
                    f.update(val)
                    f["conf"] = "adjudicated"
                    f["adjudication"] = why
                    log.append([pmid, "composition", f["label"], act, why])
        for x in p.get("phase", []):
            if x.get("conf") == "conflict":
                key = (pmid, "phase", x["label"])
                if key in MANUAL:
                    act, val, why = MANUAL[key]
                    x["conf"] = "adjudicated"
                    x["adjudication"] = why
                    log.append([pmid, "phase", x["label"], act, why])
        extra = []
        for r in p.get("rheology", []):
            if r.get("conf") != "conflict":
                continue
            key = (pmid, "rheology", r["label"])
            why = MANUAL[key][2] if key in MANUAL else (
                "同一键下两边记的是不同的量（定性描述 vs 数值，或 'other' 里的不同参数），不矛盾，两条都保留")
            r["conf"] = "complementary"
            r["adjudication"] = why
            for v in r.pop("alt", []) or []:
                extra.append({**{k: r[k] for k in ("label", "sample", "test", "unit", "cond", "src") if k in r},
                              "value": v, "conf": "single:agy", "adjudication": "从冲突中拆出的另一模型数值"})
            log.append([pmid, "rheology", r["label"], "complementary", why])
        p["rheology"] = p.get("rheology", []) + extra
        for t in p.get("release", []):
            for q in t.get("points", []):
                if q.get("conf") != "conflict":
                    continue
                dec = RELEASE.get((pmid, t.get("test"), q["label"], round(float(q["t_h"]), 1)))
                if not dec:
                    continue
                act, why = dec
                if act == "agy":
                    alt = q.get("alt") or {}
                    q["op_codex"], q["pct_codex"] = q.get("op"), q.get("pct")
                    q["op"], q["pct"] = alt.get("op"), alt.get("pct")
                q["conf"] = f"adjudicated:{act}"
                q["adjudication"] = why
                log.append([pmid, "release", f"{t.get('test')}|{q['label']}@{q['t_h']}h", act, why])
    left = sum(1 for p in d["papers"] for blk in ("formulations", "phase", "rheology") for x in p.get(blk, [])
               if x.get("conf") == "conflict")
    left += sum(1 for p in d["papers"] for t in p.get("release", []) for q in t.get("points", []) if q.get("conf") == "conflict")
    d["schema"] = "lc_extract_v1_adjudicated"
    d["adjudicated_by"] = "claude-opus-5-5 (checked against source snippets)"
    json.dump(d, open(dst, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    with open(logp, "w", encoding="utf-8") as f:
        f.write("pmid\titem\tlabel\taction\treason\n")
        for row in log:
            f.write("\t".join(row) + "\n")
    print(f"adjudicated {len(log)} items; conflicts left: {left}")


if __name__ == "__main__":
    main()
