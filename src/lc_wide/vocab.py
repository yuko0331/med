"""宽表用的统一组分名表：统一名 → (类别, 分子量 g/mol, 密度 g/mL, 常见别名)。

用途：
  1. 写进组成换算提示词，让模型把原文组分名对到统一名，并用这里的分子量 / 密度做 mol% → wt%、体积 → 质量换算；
  2. 宽表按统一名出列，少见的按类别汇总。
分子量、密度是常用近似值（混合物取代表值），够做组成换算；不用于别的计算。
别名里的缩写有歧义时（TA = 三醋酸甘油酯还是单宁酸，CO = 蓖麻油还是别的），以原文定义为准，模型要看上下文。
"""

CLASSES = {
    "lipid": "成液晶的两亲脂质（单甘酯、植烷三醇、二油酸甘油酯等）",
    "phospholipid": "磷脂（含阳离子脂质、PEG 化磷脂）",
    "oil": "油、甘油三酯、脂肪酸、维生素 E 类",
    "solvent": "有机溶剂 / 共溶剂（乙醇、NMP、丙二醇、PEG 等）",
    "aqueous": "水相（水、缓冲液、生理盐水，不含其中溶解的药物）",
    "surfactant": "表面活性剂 / 稳定剂（吐温、司盘、泊洛沙姆、Brij 等）",
    "polymer": "聚合物、无机物、其他辅料",
    "drug": "药物或被释放的模型物（荧光素、亚甲蓝等也算）",
}

# 统一名: (类别, 分子量, 密度, [别名])
VOCAB = {
    # 成液晶脂质
    "GMO": ("lipid", 356.5, 0.94, ["glyceryl monooleate", "glycerol monooleate", "monoolein", "MO", "Myverol 18-99", "Myverol 18-99K",
                                   "Rylo MG 19", "Rylo MG 13", "Rylo MG 15", "GMOrphic-80", "Capmul GMO", "Peceol", "Cithrol GMO"]),
    "MLO": ("lipid", 354.5, 0.94, ["monolinolein", "glyceryl monolinoleate", "Myverol 18-92", "Dimodan U", "Dimodan U/J", "GML"]),
    "GMS": ("lipid", 358.6, 0.97, ["glyceryl monostearate", "glycerol monostearate"]),
    "phytantriol": ("lipid", 330.6, 0.93, ["PT", "PHYT", "PYT", "3,7,11,15-tetramethyl-1,2,3-hexadecanetriol"]),
    "GDO": ("lipid", 621.0, 0.92, ["glyceryl dioleate", "glycerol dioleate", "dioleoylglycerol", "Capmul GDO"]),
    "monopalmitolein": ("lipid", 328.5, 0.94, ["MPL", "MP", "glycerol monopalmitoleate"]),
    "monoelaidin": ("lipid", 356.5, 0.94, ["ME", "glycerol monoelaidate"]),
    "selachyl_alcohol": ("lipid", 342.6, 0.92, ["SA", "selachyl alcohol"]),
    # 磷脂
    "SPC": ("phospholipid", 775.0, 1.03, ["soybean phosphatidylcholine", "soy PC", "Lipoid S100", "Lipoid S75", "Phospholipon 90G", "S100", "PC (soy)"]),
    "EPC": ("phospholipid", 770.0, 1.03, ["egg phosphatidylcholine", "egg PC", "EYPC", "egg yolk phosphatidylcholine", "Lipoid E80", "Lipoid E PC"]),
    "PC": ("phospholipid", 775.0, 1.03, ["phosphatidylcholine (source unspecified)"]),
    "lecithin": ("phospholipid", 760.0, 1.03, ["soy lecithin", "lecithin (purity unspecified)", "Epikuron 200"]),
    "DOPC": ("phospholipid", 786.1, 1.03, ["dioleoylphosphatidylcholine"]),
    "DOPE": ("phospholipid", 744.0, 1.03, ["dioleoylphosphatidylethanolamine"]),
    "DOPG": ("phospholipid", 797.0, 1.03, ["dioleoylphosphatidylglycerol"]),
    "DMPC": ("phospholipid", 677.9, 1.03, []),
    "DPPC": ("phospholipid", 734.0, 1.03, []),
    "DSPC": ("phospholipid", 790.1, 1.03, []),
    "DOTAP": ("phospholipid", 698.5, 1.0, ["1,2-dioleoyl-3-trimethylammonium-propane"]),
    "DSPE-PEG2000": ("phospholipid", 2805.0, 1.1, ["DSPE-mPEG2000"]),
    "DOPE-PEG": ("phospholipid", 2800.0, 1.1, ["DOPE-PEG2000"]),
    # 油、甘油三酯、脂肪酸
    "MCT": ("oil", 500.0, 0.95, ["medium-chain triglycerides", "Miglyol 812", "Miglyol 812N", "Labrafac Lipophile WL1349", "caprylic/capric triglyceride"]),
    "LCT": ("oil", 870.0, 0.92, ["long-chain triglycerides", "soybean oil (as LCT)"]),
    "tricaprylin": ("oil", 470.7, 0.95, ["TAG (if defined as tricaprylin)", "glyceryl tricaprylate", "trioctanoin"]),
    "triolein": ("oil", 885.4, 0.91, ["GTO", "glyceryl trioleate", "glycerol trioleate"]),
    "oleic_acid": ("oil", 282.5, 0.895, ["OA", "oleic acid"]),
    "vitamin_E_acetate": ("oil", 472.7, 0.96, ["VitEA", "tocopheryl acetate", "α-tocopheryl acetate", "VEA"]),
    "vitamin_E": ("oil", 430.7, 0.95, ["tocopherol", "α-tocopherol"]),
    "castor_oil": ("oil", 933.0, 0.96, ["castor oil", "CO (if defined as castor oil)"]),
    "sesame_oil": ("oil", 875.0, 0.92, []),
    "soybean_oil": ("oil", 875.0, 0.92, []),
    "isopropyl_myristate": ("oil", 270.5, 0.85, ["IPM"]),
    "squalene": ("oil", 410.7, 0.86, []),
    # 溶剂
    "ethanol": ("solvent", 46.07, 0.789, ["EtOH", "ET", "alcohol", "absolute ethanol"]),
    "NMP": ("solvent", 99.13, 1.028, ["N-methyl-2-pyrrolidone", "N-methylpyrrolidone"]),
    "PG": ("solvent", 76.09, 1.036, ["propylene glycol", "1,2-propanediol"]),
    "glycerol": ("solvent", 92.09, 1.26, ["glycerin"]),
    "PEG400": ("solvent", 400.0, 1.13, ["polyethylene glycol 400"]),
    "PEG300": ("solvent", 300.0, 1.125, ["polyethylene glycol 300"]),
    "PEG200": ("solvent", 200.0, 1.124, []),
    "DMSO": ("solvent", 78.13, 1.10, ["dimethyl sulfoxide"]),
    "benzyl_alcohol": ("solvent", 108.14, 1.044, ["BA (if defined as benzyl alcohol)"]),
    "benzyl_benzoate": ("solvent", 212.2, 1.118, ["BB"]),
    "DGME": ("solvent", 134.17, 0.99, ["Transcutol", "Transcutol P", "diethylene glycol monoethyl ether"]),
    "2-pyrrolidone": ("solvent", 85.1, 1.12, ["2P", "2-pyrrolidinone"]),
    "triacetin": ("solvent", 218.2, 1.16, ["glyceryl triacetate", "TA (if defined as triacetin)"]),
    "glycofurol": ("solvent", 190.0, 1.08, []),
    # 水相
    "water": ("aqueous", 18.02, 1.0, ["W", "aqueous phase", "bidistilled water", "deionized water", "PBS", "Tris buffer", "saline",
                                      "buffer", "aqueous drug solution (water part only)", "Milli-Q water"]),
    # 表面活性剂 / 稳定剂
    "Tween80": ("surfactant", 1310.0, 1.07, ["polysorbate 80", "Tween 80", "P80"]),
    "Tween20": ("surfactant", 1228.0, 1.10, ["polysorbate 20", "Tween 20"]),
    "Span80": ("surfactant", 428.6, 0.99, ["sorbitan monooleate", "SMO", "Span 80"]),
    "Span20": ("surfactant", 346.5, 1.03, ["sorbitan monolaurate", "Span 20"]),
    "F127": ("surfactant", 12600.0, 1.05, ["Pluronic F127", "poloxamer 407", "Pluronic F-127", "Kolliphor P407"]),
    "F68": ("surfactant", 8400.0, 1.06, ["Pluronic F68", "poloxamer 188"]),
    "Solutol_HS15": ("surfactant", 960.0, 1.03, ["Kolliphor HS 15", "Solutol HS 15", "macrogol 15 hydroxystearate"]),
    "Cremophor_EL": ("surfactant", 2500.0, 1.05, ["Kolliphor EL", "polyoxyl 35 castor oil"]),
    "TPGS": ("surfactant", 1513.0, 1.0, ["vitamin E TPGS", "D-α-tocopheryl polyethylene glycol succinate"]),
    "Labrasol": ("surfactant", 600.0, 1.06, ["caprylocaproyl macrogol-8 glycerides"]),
    "sodium_cholate": ("surfactant", 430.6, 1.0, []),
    "Brij": ("surfactant", 700.0, 1.0, ["Brij 97", "Brij 35", "Brij 72", "Brij 92", "Brij 30", "Brij 60", "Brij 90 (give the grade in raw)"]),
    # 聚合物 / 其他
    "PEI": ("polymer", 25000.0, 1.03, ["polyethylenimine"]),
    "chitosan": ("polymer", 100000.0, 1.0, []),
    "PVP": ("polymer", 40000.0, 1.2, ["polyvinylpyrrolidone", "povidone"]),
    "PVA": ("polymer", 30000.0, 1.2, ["polyvinyl alcohol"]),
    "HPMC": ("polymer", 86000.0, 1.3, ["hypromellose"]),
    "PLGA": ("polymer", 30000.0, 1.3, []),
    "hydroxyapatite": ("polymer", 502.3, 3.16, ["HA (if defined as hydroxyapatite)"]),
}


def table_for_prompt():
    """渲染成提示词里的表：统一名 | 类别 | 分子量 | 密度 | 别名"""
    lines = ["| canonical | class | MW (g/mol) | density (g/mL) | common raw names |", "|---|---|---|---|---|"]
    for k, (c, mw, d, syn) in VOCAB.items():
        lines.append(f"| {k} | {c} | {mw:g} | {d:g} | {', '.join(syn)} |")
    return "\n".join(lines)


def class_of(name):
    """统一名 → 类别；other:xxx 返回 None（由模型给的 class 字段决定）"""
    v = VOCAB.get(name)
    return v[0] if v else None
