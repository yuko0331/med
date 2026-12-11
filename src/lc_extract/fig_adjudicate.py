"""对扒图合并结果里的冲突做裁定，输出裁定后的数据和日志。

用法：python3 -I src/lc_extract/fig_adjudicate.py <fig_merged.json> <out.json> <log.tsv>
两类规则：
  1. 通用规则
     - 冲突点里一个模型自洽失败（像素位置和读数对不上）、另一个自洽通过 → 取自洽通过的那个
     - 两个模型给同一条曲线（像素位置重合）贴了不同标签 → 先保留 codex 的标签，列入日志待核
  2. 逐条决定（MANUAL / PHASE_MAP）：Claude 对照叠加图和原图写死在下面，每条附理由
"""
import json, re, sys

# (task_id, 面板, 曲线标签) -> (动作, 理由)；动作：codex / agy / mean / drop / label:<新标签>
MANUAL = {
    ("31544551_fig2", "E", "FQ"): (
        "agy", "FQ 和 FH 前 2 h 几乎重合；放大核对：codex 在 0.67 h、2 h 点到了 FH 的三角形上，agy 落在 FQ 的方块上"),
    ("31544551_fig2", "E inset", "FQ"): ("agy", "同上（插图，µg）"),
    ("28814112_fig4", "B", "MTZ30_loading_study"): (
        "mean", "4 h 处几条曲线重叠，放大也分不清；两个读数 18.4 / 15.1 都在合理范围，取均值"),
    # 34103913 图 7：7 条曲线颜色相近、早期挤在一起，图例只能部分对上，整张图要人工复核
    ("34103913_fig7", "A", "SN-Loaded P1"): ("drop", "0.5 h 处曲线挤在一起，两个读数 43.3 / 36.0 对应不同曲线，分不清，不用"),
    ("34103913_fig7", "B", "5-FU-Loaded P1"): ("drop", "1 h 处曲线挤在一起，分不清，不用"),
    ("34103913_fig7", "B", "SN+5-FU-Loaded P2"): ("drop", "1 h 处曲线挤在一起，分不清，不用"),
    # 5ER97CGU：图例颜色和正文对不上。正文（及 Table S2）：#102 第 1 天 88.32%、第 7 天约 100%；#103 第 1 天 61.54%、第 7 天 92.16%。
    # 图上按图例读出的 #102 / #103 正好相反（61 / 87），按正文对调标签
    ("5ER97CGU_fig2", "B", "Depot #102"): ("label:Depot #103", "图例与正文矛盾，按正文 / Table S2 对调 #102、#103"),
    ("5ER97CGU_fig2", "B", "Depot #103"): ("label:Depot #102", "同上"),
    ("5ER97CGU_fig5", "A", "Depot #102"): ("label:Depot #103", "同上"),
    ("5ER97CGU_fig5", "A", "Depot #103"): ("label:Depot #102", "同上"),
    ("34103913_fig7", "B", "5-FU-Loaded P3"): (
        "mean", "24 / 48 h 平台：codex 落在蓝线（92.1），agy 落在绿线（95.3），图例颜色对不准；两个读数都 > 90，取均值，不影响判档"),
    # ---- 交接包 PDF 批次（Gemini 交叉核对后）----
    # 配对错位：两个模型读的是同一批像素点，早期点的 x 差一两个像素，按最近 x 配对时错开了一位；同一像素处两边 y 一致
    ("7XL4KIIS_fig4", "A", "GMO_IrHCl"): (
        "codex", "配对错位：0–2 h 的点两边像素位置和 y 都一致（14.1 / 15.8 / 15.0），只是 x 一个读 1.0/1.6 h、一个读 0.5/1.1 h"),
    ("45THJF37_fig5", "B", "8:2 polydatin"): (
        "codex", "配对错位：agy 漏读了约 1 h 的第一个点，后面的点错开一位配对；同一像素处两边读数一致（7.5/7.4、12.8/13.0）"),
    ("45THJF37_fig5", "B", "4:6 polydatin"): ("codex", "同上，agy 漏读第一个点（1.5%），它的 4.7 对的是 codex 的第二个点"),
    ("KCSUX5UX_fig8", "A", "PHY2"): (
        "codex", "配对错位：前 4 个点两边像素位置和 y 一致（5.2/7.6/10.3/13.0），x 轴 0–4000 min，1 像素约 9 min，x 读数差不到 1 像素"),
    ("UFZWTNIH_fig4", "B", None): (
        "codex", "配对错位：agy 的早期点 x 比 codex 偏左 1–4 像素，同一像素高度两边 y 一致；这几条曲线没有图例，没并进释放数据集"),
    ("WFP8INZ5_fig6", "Fig. 6", "(a)"): (
        "codex", "配对错位（每分钟一个点，两边 x 差 0.2 min）；这张图是体内注射部位放射性残留（闪烁显像），不是体外释放，没并进释放数据集"),
    ("KCSUX5UX_fig6", "B", "PHY5DO2"): (
        "mean", "2 h 处 6 条曲线挤在 0–0.7% 之间，两边把接近 0 的那个点分给了不同曲线（PHY2DO2 / PHY5DO2）；差 0.45 个百分点，取均值，不影响判档"),
    # KCSUX5UX 图 5：自动连续采样，曲线是密集的点加误差棒，没有离散的采样时间；两个模型在第一小时取的时间不同
    # （codex 24/60 min，agy 36/72 min），配对时被当成了同一点。10 条曲线在 y 轴附近挤成一团，放大 6 倍也分不清
    # 每个读数落在哪条线上。为保证每条曲线单调、来自同一次描线，早期段统一用 codex；120 min 以后两边一致，
    # t50（MO15 / MO10 约 0.5 h，其余 > 2 h）和档位都不受影响。整张图列入人工复核。
    ("KCSUX5UX_fig5", "a", "MO2"): ("codex", "连续采样曲线早期段，两个模型取的时间不同（24/60 vs 36/72 min），分不清，统一用 codex；待人工复核"),
    ("KCSUX5UX_fig5", "a", "MO2D1"): ("codex", "同上"),
    ("KCSUX5UX_fig5", "a", "MO10"): ("codex", "同上"),
    ("KCSUX5UX_fig5", "a", "MO10D1"): ("codex", "同上"),
    ("KCSUX5UX_fig5", "a", "MO15"): ("codex", "同上"),
    ("KCSUX5UX_fig5", "a", "MO15D2"): (
        "codex", "120 / 240 min 处中间 4 条曲线（MO15D1、MO15D2、MO10D1、MO10D2）两个模型的归属顺序不同，曲线同样式无标记，只能靠右端标签倒推；统一用 codex，待人工复核"),
    ("KCSUX5UX_fig5", "b", "PHY2"): ("codex", "同图 5a：早期段两个模型取的时间不同（60 vs 36/72 min），统一用 codex；待人工复核"),
}

# (task_id, 原始相区标签) -> (标准相态, 理由)；两个模型对同一相区归类叫法不同时用
PHASE_MAP = {
    ("26257519_fig1", "OLS"): ("other", "OLS = 不透明液体体系（opaque liquid systems），原文只按外观分类，没说是乳液，保守记 other"),
    ("JTMZFZIH_fig2", "L"): ("isotropic", "图注：L = liquid，各向同性液相，原文没区分 L1 / L2"),
}


def norm(s):
    return re.sub(r"[^a-z0-9+]", "", str(s or "").lstrip("~").lower().replace("α", "a"))


def main():
    src, dst, logp = sys.argv[1:4]
    d = json.load(open(src, encoding="utf-8"))
    log = []
    for t in d["tasks"]:
        tid = t["task_id"]
        for pan in t["panels"]:
            if "series" in pan:
                for se in pan["series"]:
                    key = (tid, str(pan.get("panel") or ""), se.get("label") or se.get("legend"))
                    man = MANUAL.get(key)
                    if man and man[0].startswith("label:"):
                        new = man[0].split(":", 1)[1]
                        se["label_orig"], se["legend_orig"] = se.get("label"), se.get("legend")
                        se["label"] = se["legend"] = new
                        se["label_agy"] = se["legend_agy"] = None
                        se["label_agree"] = True
                        log.append([tid, "series_label", f"{key[1]}|{key[2]}", man[0], man[1]])
                    elif se.get("match") == "paired" and se.get("label_agree") is False:
                        # 一边没给标签、或一边写在 label 一边写在 legend 但文字相同的，不算分歧
                        ta = {norm(v) for v in (se.get("label"), se.get("legend")) if v}
                        tb = {norm(v) for v in (se.get("label_agy"), se.get("legend_agy")) if v}
                        if ta and tb and not (ta & tb):
                            log.append([tid, "series_label", f"{key[1]}|{key[2]}", "keep_codex_label",
                                        f"两模型标签不同：codex={se.get('label') or se.get('legend')}，agy={se.get('label_agy') or se.get('legend_agy')}；待核"])
                    for p in se["points"]:
                        if p["conf"] != "conflict":
                            continue
                        act, why = (man if man and not man[0].startswith("label:") else (None, None))
                        sa, sb = p.get("selfcheck_codex"), p.get("selfcheck_agy")
                        if act is None and sa is not None and sb is not None:
                            if sa > 0.03 >= sb:
                                act, why = "agy", "codex 自洽失败（像素位置和读数对不上），取 agy"
                            elif sb > 0.03 >= sa:
                                act, why = "codex", "agy 自洽失败（像素位置和读数对不上），取 codex"
                        if act is None:
                            continue
                        if act == "drop":
                            p["conf"] = "dropped"
                        else:
                            p["y"] = {"codex": p.get("y_codex"), "agy": p.get("y_agy")}.get(act) if act != "mean" else \
                                round((p["y_codex"] + p["y_agy"]) / 2, 4)
                            p["conf"] = f"adjudicated:{act}"
                        p["adjudication"] = why
                        log.append([tid, "point", f"{key[1]}|{key[2]}|x={p.get('x')}", act, why])
            elif "grid" in pan:
                for g in pan.get("grid") or []:
                    if g.get("phase_disagree"):
                        k = (tid, norm(g.get("raw")))
                        hit = next((v for kk, v in PHASE_MAP.items() if kk[0] == tid and norm(kk[1]) == k[1]), None)
                        if hit:
                            g["phase"], g["phase_disagree"] = hit[0], False
                            g["adjudication"] = hit[1]
                for m in pan.get("marks") or []:
                    hit = next((v for kk, v in PHASE_MAP.items() if kk[0] == tid and norm(kk[1]) == norm(m.get("phase_raw"))), None)
                    if hit and m.get("phase") != hit[0]:
                        m["phase_model"], m["phase"] = m.get("phase"), hit[0]
                for item in pan.get("label_disagree") or []:
                    hit = next((v for kk, v in PHASE_MAP.items() if kk[0] == tid and norm(kk[1]) == norm(item["raw"])), None)
                    log.append([tid, "phase_label", item["raw"], hit[0] if hit else "unresolved",
                                hit[1] if hit else f"codex={item.get('codex')}，agy={item.get('agy')}"])
    d["schema"] = "lc_fig_v1_adjudicated"
    json.dump(d, open(dst, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    with open(logp, "w", encoding="utf-8") as f:
        f.write("task_id\titem\tkey\taction\treason\n")
        for r in log:
            f.write("\t".join(map(str, r)) + "\n")
    left = sum(1 for t in d["tasks"] for pan in t["panels"] for se in pan.get("series") or [] for p in se["points"]
               if p["conf"] == "conflict")
    print(f"logged {len(log)} decisions; release conflicts left: {left}")


if __name__ == "__main__":
    main()
