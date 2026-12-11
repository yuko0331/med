"""两个模型给同一处方起了不同名字、自动规则配不上的，逐篇写在这里（Claude 对照原文 / 两边的备注核过）。

compare.label_map 的自动规则只处理稳妥的情况：归一化后同名、组成完全相同、去载药后缀同名、
词相同只是顺序不同、组成数值相同且两边唯一。缩写（Glc = glucose）、一边多几个词（GD90_10_film / 90_10_film）
这类要人工判断，放这里。格式：研究 ID -> [(codex 标签, agy 标签, 理由)]。
"""

MANUAL_ALIAS = {
    # ---- PMC 批 ----
    "34547899": [(f"MO_{x}_cub_F{f}", f"MO_cub{g}_{x}", "codex 的 F0 / F1 = 不加 / 加 1 wt% F-127（见其 extra 字段），agy 写作 cub0 / cubF127")
                 for x in ("blank", "DPH", "CBX", "CZH", "AZL") for f, g in (("0", "0"), ("1", "F127"))],
    "37631245": [
        ("90_10_film", "GD90_10_film", "GD = GMO/DOTAP，比例相同"),
        ("97.5_2.5_Wgt90", "GD97.5_2.5_Wgt90", "同上"),
        ("95_5_Wgt90", "GD95_5_Wgt90", "同上"),
    ],
    "38335540": [("Tri-C9_PVP", "Tri-C9_PVP_EtOH", "两边备注都是成型不良、被筛掉的那组微针，EtOH 只是溶剂写进了名字")],
    "40087294": [(f"{v} ({d})", f"{v}_{a}", "Fin = finasteride，Sil = silodosin，Fin_Sil = 两药合用（combination）")
                 for v in ("TW ME", "TW-Ethanol ME", "TW-PG ME")
                 for d, a in (("finasteride", "Fin"), ("silodosin", "Sil"), ("combination", "Fin_Sil"))],
    # ---- 交接包 PDF 批 ----
    "B8L5AS8H": [
        ("Hexagonal phase without tuning agent", "MO63", "MO 63 / 液体石蜡 7 / 水相 30，不加调节剂"),
        ("PE10", "MO53_PE10", "组成数值一致：MO 53 / PE 10 / PO 7 / 水相 30"),
        ("PE20", "MO43_PE20", "同上"), ("PE25", "MO38_PE25", "同上"), ("PE30", "MO33_PE30", "同上"),
        ("TC1", "MO63_TC1", "同上，TC 1"), ("TC5", "MO63_TC5", "同上，TC 5"), ("TC10", "MO63_TC10", "同上，TC 10"),
    ],
    "P6PFEHVT": [
        ("QII GMO glucose", "QII_GMO_Glc", "Glc = glucose"),
        ("QII PHYT glucose", "QII_PHYT_Glc", "同上"),
        ("HII PHYT+VitEA glucose", "HII_PHYT+VitEA_Glc", "同上"),
        ("QII GMO Allura Red", "QII_GMO_AR", "AR = Allura Red"),
        ("QII PHYT Allura Red", "QII_PHYT_AR", "同上"),
        ("HII PHYT+VitEA Allura Red", "HII_PHYT+VitEA_AR", "同上"),
        ("PHYT + VitEA", "PHYT+VitEA_10", "同一空白脂质混合物（含 10% 维生素 E 醋酸酯）"),
    ],
    "ZWMALSGT": [
        ("F1_8mg/g", "ISV2_8mg", "原文 F1 在图 2、5、6a、8 里又叫 ISV2（agy 备注），组成相同"),
        ("F1_12mg/g", "ISV2_12mg", "同上"),
    ],
    "H9IBF44J": [
        ("LipidSolution1_LAMP9", "LCFS_1_9", "脂质溶液 : LAMP = 1 : 9"),
        ("LipidSolution9_LAMP1", "LCFS_9_1", "脂质溶液 : LAMP = 9 : 1"),
        ("L1 with Bup⋅HCl", "L1_Bup", "L1 载盐酸布比卡因"),
        ("L2 with Bup⋅HCl", "L2_Bup", "L2 载盐酸布比卡因"),
    ],
    "ISNENPG7": [
        ("MCT", "GMO/SPC_MCT", "codex 只写了释放调节剂名，处方都是 GMO/SPC 布比卡因液晶加该调节剂"),
        ("Triacetin", "GMO/SPC_Triacetin", "同上"),
        ("PEG400", "GMO/SPC_PEG400", "同上"),
        ("Tween 20", "GMO/SPC_Tween20", "同上"),
    ],
    "EWRMLJJW": [("GML_PPLHCl31_0.7_0.3", "GML_W_0.7_0.3_PPLHCl31", "GML : 水 = 0.7 : 0.3、盐酸普萘洛尔 31%，W 只是把水写进了名字")],
    "3H2XUCEA": [("PFF/siRNA intratumoral", "PFF/siRNA", "两边备注都是复合 30 min 后瘤内注射的那组")],
    "7FWM7E9N": [("Run 2", "Run2_3_15", "设计的中心点重复（第 2、3、15 号实验组成相同），两边都把三次的 24 h 值记在一个名下")],
    "45THJF37": [(f"{r} {d}", f"SPC:GDO = {r} ({a})", f"{a} = {d}，SPC:GDO 比例相同")
                 for r in ("8:2", "6:4", "4:6")
                 for d, a in (("methylene blue", "MB"), ("polydatin", "PD"), ("luteolin", "LUT"))],
    "V6GD9UVW": [(f"{base}_{mw}", f"{base}_FD{k}", f"FD{k} = 分子量 {mw} 的 FITC-葡聚糖")
                 for base in ("PHYT55_OA15_ST30", "PHYT65_OA20_ST15")
                 for mw, k in (("4000", "4k"), ("7100", "7.1k"), ("21000", "21k"))],
    "MI6NWFC2": [
        ("5%, micronized", "ACV5_mic", "5% 阿昔洛韦，微粉化"),
        ("5%, nonmicronized", "ACV5_nonmic", "5% 阿昔洛韦，未微粉化"),
    ],
    "UFZWTNIH": [(c, a, "空白体系：agy 一条记了两个 pH 的分配系数，codex 按 pH 拆成主条目和 _PBS7.4，对到主条目")
                 for c, a in (("1", "GMO100_R0"), ("4a", "GMO95_MCT5_R0"), ("5a", "GMO80_MCT20_R0"), ("6a", "GMO60_MCT40_R0"))],
}
# 34547899 的本体凝胶 MO_DPH_bulk / MO_bulk_DPH、XH73669U 的 "blank +Na-DFC" / "blank_Na-DFC" 这类
# 只是词序或分隔符不同的，由自动规则处理，不用写在这里。
# 没合并的：MI6NWFC2 codex 的 "40%" 对应 agy 的 ACV40_mic 还是 ACV40_nonmic 分不清，两条都留。


def manual_for(pid):
    """-> {codex 标签: agy 标签}"""
    return {c: a for c, a, _ in MANUAL_ALIAS.get(str(pid), [])}
