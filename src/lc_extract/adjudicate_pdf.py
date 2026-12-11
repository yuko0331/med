"""交接包 PDF 批次：对 merge.py 合并后仍是 conflict 的条目做最终裁定（相态、释放点、体内指标、流变）。

用法：python3 -I src/lc_extract/adjudicate_pdf.py merged_pdf.json out.json log.tsv
依据：Claude 逐条对照原文（conflicts.py 输出的片段，再到 data/fulltext/handoff_md 里查上下文）。
流变沿用 adjudicate.py 的通用规则：同一键下两边记的是不同的量 → complementary，两条都保留。
"""
import json, sys

# 相态：(研究ID, 标签) -> (动作, 理由)；动作 codex / agy / complementary
PHASE = {
    # KCSUX5UX 的 MO / PHY 两条：处方名配对修正后不再出现。原来是空白处方组成都记成 PHCl = 0，
    # MO 被随机配给了 PHYD2 (blank)，拿 PHYD2 的 H2 和 MO 的 Pn3m 比出了假冲突（Table 2：MO、PHY 空白都是 Pn3m）
    ("ISNENPG7", "GMO/SPC"): ("agy", "3.1 节：含 SPC 的体系水化后主要是反六方 H2（扇形双折射纹理，Fig. 1A–C）；isotropic 说的是注射前的前体溶液"),
    ("ISNENPG7", "GTO/SPC"): ("agy", "同上"),
    ("ISNENPG7", "SMO/SPC"): ("agy", "同上"),
    ("NCWPKCWT", "F1"): ("codex", "SAXS：所有凝胶以 Pn3m 立方相为主（√2:√3:√4:√6:√8）"),
    ("NCWPKCWT", "F2"): ("codex", "同上"),
    ("NCWPKCWT", "F3"): ("codex", "同上"),
    ("NCWPKCWT", "F4"): ("codex", "同上"),
    ("JTMZFZIH", "W/GMO/GME"): ("complementary", "Table 3：20 / 34 °C 列为立方相，40 °C 列为反六方相；两个模型各记了一个温度"),
    ("3ZBUKA8Z", "BRIJ-90"): ("complementary", "随含水量变化：一边记的是层状相，一边记的是偏光下各向同性 / H1 + 水；条件不同，两条都留"),
}
for lab in ("PHYT", "PHYT–GNR", "GMO", "ME"):
    PHASE[("8X4P8E3A", lab)] = ("complementary", "相态随温度 / 激光加热变化（Pn3m → H2 → L2 等），两个模型记的是不同温度下的状态，都保留")

# 释放点：(研究ID, 标签, 时间h, 原值) -> (动作, 新值, 理由)；原值 None 表示该标签该时间的全部冲突点
RELEASE = {}
for lab in ("F1", "F2", "F3", "F4", "F5", "F6"):
    RELEASE[("JE6NL5WV", lab, 672.0, None)] = ("codex", None, "3.2 节：除 F8 外所有处方 28 d 累计释放 < 20%（Fig. 3A）")
RELEASE[("JE6NL5WV", "F7", 672.0, 20)] = ("codex", None, "同上，F7 也在 < 20% 之列")
RELEASE[("JE6NL5WV", "F7", 672.0, 10)] = ("drop", None, "3.4 节只说 F7 释放量第二多，没给数，“> 10%”是推断，不用")
RELEASE[("JE6NL5WV", "F8", 672.0, None)] = ("agy", None, "F8 是“< 20%”的例外，且比 F7 再高约 60%，取 “> 20%”")
for v in (81.21, 87.43, 88.17, 89.77):
    RELEASE[("CRW4I3WL", "Run 2", 1440.0, v)] = (
        "drop", None, "Codex 把第 3/7/8/11 号实验的值都记在 Run 2 下（中心点组成相同）；Gemini 已按各自编号记录，这里删掉重复")
for lab in ("F1", "F2", "F3"):
    RELEASE[("6EJFSN76", lab, 720.0, None)] = ("eq", None, "两边数值相同，只是一个记 ≈ 一个记 =；原文给的是确切数值，记 =")

# 体内指标：(研究ID, 组标签, 指标名) -> (新值, 理由)
INVIVO = {
    ("H9IBF44J", "G with Bup⋅HCl", "Sensory block onset"): ("< 1", "“within one hour” 即 < 1 h，两边意思相同"),
    ("H9IBF44J", "L1 with Bup⋅HCl", "Sensory block onset"): ("< 1", "同上（别名配对 L1_Bup 后出现）"),
    ("H9IBF44J", "L2 with Bup⋅HCl", "Sensory block onset"): ("< 1", "同上（别名配对 L2_Bup 后出现）"),
}


def main():
    src, dst, logp = sys.argv[1:4]
    d = json.load(open(src, encoding="utf-8"))
    log = []
    for p in d["papers"]:
        sid = p["pmid"]
        extra_phase = []
        for x in p.get("phase", []):
            if x.get("conf") != "conflict":
                continue
            dec = PHASE.get((sid, x.get("label")))
            if not dec:
                continue
            act, why = dec
            alts = x.get("phase_alt") or []
            if act == "agy" and alts:
                x["phase_codex"], x["phase"] = x.get("phase"), alts[0]
                x["conf"] = "adjudicated:agy"
            elif act == "codex":
                x["conf"] = "adjudicated:codex"
            elif act == "complementary":
                x["conf"] = "complementary"
                for a in alts:
                    extra_phase.append({**{k: v for k, v in x.items() if k not in ("phase", "phase_alt", "conf")},
                                        "phase": a, "conf": "single:agy", "adjudication": "从冲突中拆出的另一模型相态"})
            x["adjudication"] = why
            log.append([sid, "phase", x.get("label"), act, why])
        p["phase"] = p.get("phase", []) + extra_phase
        for t in p.get("release", []):
            for q in t.get("points", []):
                if q.get("conf") != "conflict":
                    continue
                dec = RELEASE.get((sid, q["label"], round(q["t_h"], 1), q.get("pct"))) or \
                      RELEASE.get((sid, q["label"], round(q["t_h"], 1), None))
                if not dec:
                    continue
                act, _, why = dec
                alt = q.get("alt") or {}
                if act == "drop":
                    q["conf"] = "dropped"
                elif act == "agy":
                    q["op_codex"], q["pct_codex"] = q.get("op"), q.get("pct")
                    q["op"], q["pct"] = alt.get("op"), alt.get("pct")
                    q["conf"] = "adjudicated:agy"
                elif act == "codex":
                    q["conf"] = "adjudicated:codex"
                elif act == "eq":
                    q["op"] = "="
                    q["conf"] = "adjudicated"
                q["adjudication"] = why
                log.append([sid, "release", f"{q['label']}@{q['t_h']}h={q.get('pct_codex', q.get('pct'))}", act, why])
        for g in p.get("invivo", []):
            for m in g.get("metrics", []):
                if m.get("conf") != "conflict":
                    continue
                dec = INVIVO.get((sid, g.get("label"), m.get("name")))
                if dec:
                    m["value_codex"], m["value"] = m.get("value"), dec[0]
                    m["conf"] = "adjudicated"
                    m["adjudication"] = dec[1]
                    log.append([sid, "invivo", f"{g.get('label')}|{m.get('name')}", "set", dec[1]])
        extra = []
        for r in p.get("rheology", []):
            if r.get("conf") != "conflict":
                continue
            why = "同一键下两边记的是不同的量（定性描述 vs 数值，或不同参数），不矛盾，两条都保留"
            r["conf"] = "complementary"
            r["adjudication"] = why
            for v in r.pop("alt", []) or []:
                extra.append({**{k: r[k] for k in ("label", "sample", "test", "unit", "cond", "src") if k in r},
                              "value": v, "conf": "single:agy", "adjudication": "从冲突中拆出的另一模型数值"})
            log.append([sid, "rheology", r.get("label"), "complementary", why])
        p["rheology"] = p.get("rheology", []) + extra
    left = collections_count(d)
    d["schema"] = "lc_extract_v1_adjudicated"
    d["adjudicated_by"] = "claude-opus-5-5 (checked against source text)"
    json.dump(d, open(dst, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    with open(logp, "w", encoding="utf-8") as f:
        f.write("study_id\titem\tlabel\taction\treason\n")
        for row in log:
            f.write("\t".join(map(str, row)) + "\n")
    print(f"adjudicated {len(log)} items; conflicts left: {left}")


def collections_count(d):
    n = {}
    for p in d["papers"]:
        for blk in ("formulations", "phase", "rheology"):
            for x in p.get(blk, []):
                if x.get("conf") == "conflict":
                    n[blk] = n.get(blk, 0) + 1
        for t in p.get("release", []):
            for q in t.get("points", []):
                if q.get("conf") == "conflict":
                    n["release"] = n.get("release", 0) + 1
        for g in p.get("invivo", []):
            for m in g.get("metrics", []):
                if m.get("conf") == "conflict":
                    n["invivo"] = n.get("invivo", 0) + 1
    return n


if __name__ == "__main__":
    main()
