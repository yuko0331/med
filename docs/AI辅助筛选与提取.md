# AI 辅助筛选与数据提取方案

> 版本 v0.1 · 2026-11-25 · 待组内讨论 · 配套 [研究方案.md](研究方案.md) 第 5–6 节、[schema.sql](../db/schema.sql) 的 `screening_decision` 表

AI 在这个项目里干三件事：**题录筛选的第二位筛选人、全文阶段的分诊员、录入和扒曲线的预填员**。每一件都先在小样本上和人工对比，过了门槛才放量；每一次 AI 判定都记到"模型 ID + 提示词版本"。

题录筛选不是瓶颈（1500–3000 篇，人也筛得完）。真正省人力的是全文提取和扒曲线——schema 开头就写了"录入是瓶颈"。

---

## 1. 先处理：主线 E1 已有公开数据集

查资料时发现的，比"怎么筛"更影响方案：

- **Bao et al., *Sci Data* 2025, 12, 364**（多伦多大学 Allen 组，与参考文献 B Bannigan 2023 同组）公开了 PLGA 微球数据集：113 篇文献、321 条体外释放曲线、89 种药、4913 个时间点。曲线用 WebPlotDigitizer 扒，文献来自 Web of Science 人工筛选。同组在 Mendeley 上还有一个 PLGA 纳米粒处方数据集。
- **Sharma et al., *Pharmaceutics* 2026, 18, 805** 用这批数据分析后认为：分组验证下，文献常报的处方变量只能支撑很弱的处方级预测，属于"信息受限"。

对我们的三点影响：

| | 怎么用 |
|---|---|
| **新意** | Q1"PLGA 释放的关键因素"本身不再新。差异化要靠 H1 方法学混杂校正、NP 体系、Q3 体外–体内关联、微针线。**需组内讨论** |
| **种子数据** | 可直接并入 E1，前提是许可证允许、字段能映射到我们的 schema |
| **金标准** | 让 AI 跑同一批文献，和他们人工扒的值对比——AI 提取的外部验证集，本身就能写进方法学 |

**已核实（2026-11-25，对照 PMC 全文）**：

- **Bao 2025**：
  - 只有微球，只收乳化法；纳入标准要求释放时长 ≥ 72 h、最终释放 > 60%。
  - 字段里**没有**释放介质 pH、温度、体积、装置、转速和聚合物端基，只有介质中增溶剂的浓度。
  - `PDI` 列是原料聚合物的分子量分散度，不是粒径 PDI。
  - 数据在 Mendeley 上有 4 个 Excel 和 2 个 notebook。要读 `mp_dataset_initial.xlsx`：药名、DOI、制备方法只在这张表里。
  - Gemini 核查的许可证为 CC BY 4.0，下载时再确认。
- **Goren 2025**（*Sci Data* 2025, 12, 1182，同组的 PLGA 纳米粒数据集）：59 篇、433 个处方、65 种小分子，只收纳米沉淀法，**没有释放数据**。
- **Sharma 2026**：除了留一篇文献验证（n、K、24 h 突释的合并 R² 分别为 −0.061、−0.040、−0.180），还算了不加协变量的按文献 ICC（0.702、0.638、0.459）。

对 AI 流程的直接影响有三点：

- **补录**：把 Bao 的 113 篇文献放进第 6 节的提取流程，补录方法学字段和端基。这既是 H1 / H4 的数据前提（研究方案第 1 节末），也是一次现成的 AI 提取对照：已有的字段直接和 Bao 的人工值比。
- **筛选起点**：Goren 的 59 篇 DOI 可作 NP 线全文筛选的起点，优先找其中同时报了释放或体内分布的文献。
- **检索**：我们自己的检索要正常纳入没释放到 60% 的曲线，不能沿用 Bao 的纳入标准。

---

## 2. 全流程

```
检索        PubMed E-utilities + OpenAlex API + WoS 导出（Scholar 补漏）
  ↓         按 DOI 去重 → publication（存 abstract、source_db）
题录筛选    AI 全量筛 + 人工校准集 → holdout 召回率 ≥ 95% 才放量
  ↓         人看 AI 的 include / uncertain，AI 的 exclude 抽查 10%
获取全文    PMC / Europe PMC 的 JATS XML 优先，其次机构合法下载的 PDF
  ↓         → data/fulltext/{pub_id}.xml|.pdf
全文筛选    AI 判纳排 + 估处方数 / 终点 / 数据位置
  ↓         → v_extraction_queue（数据密度高的先录）
结构化提取  AI 按 schema 预填 JSON（每个值带原文引用）→ 人逐条核对 → 入库
  ↓
扒曲线      AI 初扒 → 画回原图叠加 → 人看叠加图；不过关回退 WebPlotDigitizer
```

---

## 3. 题录筛选

### 3.1 判定规则

把研究方案 4.3 / 4.4 拆成逐条检查清单。**题录阶段只排"明确不符"的**：综述、非聚合物载体、与递送无关、明显复方。"有没有可数字化数据""处方能不能复现"摘要里看不出来，一律判 `uncertain` 送全文。

排除理由用 `screening_decision.exclude_reason` 的固定代码，和纳排标准一一对应：

| 代码 | 对应标准 | 题录阶段能判？ |
|---|---|---|
| `review_or_nonprimary` | 4.4 综述 / 会议摘要 / 专利 / 学位论文 | ✅ |
| `not_polymer_carrier` | 4.3-4 脂质体、无机载体、树枝状大分子 | ✅ |
| `not_delivery_system` | 与药物递送无关 | ✅ |
| `combination_drug` | 4.4 两种以上 API 共载 | 多数能 |
| `out_of_scope_date_language` | 4.3-1 年份 / 语种 | ✅ |
| `no_quantitative_endpoint` | 4.3-2 无 E1/E2/E3 定量数据 | 部分 |
| `data_not_extractable` | 4.4 只有定性描述或趋势图 | ❌ 留到全文 |
| `formulation_not_reproducible` | 4.3-3 载体用量 / 投料量不明 | ❌ 留到全文 |
| `duplicate` | 4.4 同组同数据重复发表 | ❌ 留到全文 |
| `fulltext_unavailable` | 4.3-1 | 全文阶段 |

### 3.2 AI 输出格式

用结构化输出（`output_config.format` 给 JSON Schema），每篇一个对象：

```json
{
  "decision": "include | exclude | uncertain",
  "exclude_reason": "review_or_nonprimary | ... | null",
  "criteria": {
    "polymer_carrier":       "yes | no | unclear",
    "delivery_system":       "yes | no | unclear",
    "primary_research":      "yes | no | unclear",
    "single_api":            "yes | no | unclear",
    "quantitative_endpoint": "yes | no | unclear"
  },
  "form_family_guess": "NP_MP | MN | GEL | OTHER | unclear",
  "rationale": "一句话理由 + 摘要原句"
}
```

任何一条 `criteria` 是 `unclear`，`decision` 就不能是 `exclude`。这条写进提示词，也在入库脚本里校验。

`confidence` 列可以存模型自报的置信度，但 LLM 自报置信度校准性差，**只用来排人工复核的先后，不作判定阈值**。

### 3.3 校准流程（放量前必须过）

1. **抽校准集**：主线、微针线各随机抽 300 篇。校准集里金标准纳入的不足 50 篇就加抽，否则召回率的置信区间太宽。
2. **人工金标准**：两人独立筛（`reviewer_type='human'`），分歧由第三人裁定（`'adjudicator'`）。
3. **AI 筛同一批**：`is_calibration=1`；校准集按 1:1 随机分成 `dev` 和 `holdout`（`calibration_split`）。
4. **只在 dev 上改提示词**。每改一次升版本号（`screen_ta_v1` → `v2`），旧结果不覆盖。
5. **在 holdout 上出数**：

   ```bash
   sqlite3 -header -column /Users/yuko/xxcode/med/db/litdb.sqlite "SELECT * FROM v_screening_recall;"
   ```

   **门槛：holdout 召回率 ≥ 0.95**。AI 判 `uncertain` 会送人看，算作召回。同时看 `auto_exclude_rate`，也就是 AI 自动排掉、省下人工的比例。

### 3.4 放量后

- AI 筛剩余全部题录。
- 人看 AI 判 `include` 和 `uncertain` 的。
- AI 判 `exclude` 的随机抽 10% 人工复核。抽查中只要发现一篇应纳入的，就停下来回 dev 集重调提示词。

### 3.5 参考数字（别直接套用）

- otto-SR（medRxiv 2025 预印本，未经同行评审，工具未公开）：筛选敏感度 96.7%，双人人工 81.7%；提取准确率 93.1%，人工 79.7%。
- 另一篇提示词研究里，最好的提示词敏感度只有 72% 左右。**同样是 LLM，不校准可能差很多。**

---

## 4. 全文获取

| 来源 | 格式 | 说明 |
|---|---|---|
| PMC / Europe PMC 开放获取 | JATS XML | 首选。Europe PMC REST API 按 PMCID 取 `fullTextXML` |
| 机构订阅 | PDF | 人工下载，遵守出版商条款，**不批量爬取** |
| 拿不到 | — | `fulltext_format='unavailable'`，排除理由 `fulltext_unavailable` |

- 存到 `data/fulltext/{pub_id}.xml` 或 `.pdf`，路径写进 `publication.fulltext_path`。
- **XML 比 PDF 准得多**：一篇用开源 LLM 提取纳米粒设计参数的学位论文（Abdulai 2025）发现，PDF 的错误主要来自 OCR。
- PDF 直接交给 Claude，它同时读每页的图像和文字，图里的信息不会丢。不建议先 OCR 成纯文字再喂——扒曲线要看图。
- 表格特别多的 PDF 可以先用 MinerU / Docling 解析表格作辅助输入。注意 MinerU 是 AGPL-3.0 许可。
- **全文不随数据库公开**，只公开结构化数据和 DOI。

---

## 5. 全文筛选与分诊

AI 读全文，判 4.3-2、4.3-3 和 4.4 的重复发表 / 复方；同时输出分诊信息，写进同一行 `screening_decision`（`stage='full_text'`）：

| 字段 | 内容 |
|---|---|
| `endpoints_reported` | `E1` / `E1,E2` / `E3` …… |
| `n_formulations_est` | 估计的独立处方数 |
| `data_locations` | `Fig 3a; Fig 4; Table 2` |
| `form_family_guess` | 分流到哪条线 |

`v_extraction_queue` 按处方数从多到少排出录入顺序，落实研究方案风险表里"优先录数据密度高的文献"。**同时报了 E1 和 E2 的文献对 Q3 最值钱，可以额外置顶。**

全文阶段量小（几百篇），AI 判排除的全部人工过一眼，看 `rationale` 即可。

---

## 6. 结构化提取（AI 预填 + 人核对）

**输入**：全文 + 从 `schema.sql` 生成的 JSON Schema。枚举值和 CHECK 约束保持一致，模型只能在合法取值里选。

**输出规则**（写进提示词）：

1. 每个值都带 `source_location`（表 X / 图 Y / 第 Z 节）和原文片段。**没有原文依据的值不入库。**
2. 原文没写就填 `null`，不许推算、不许套"常用值"。
3. **模型只抄原始值和原始单位**（`*_reported_value` / `*_reported_unit`），单位换算由脚本做。不让模型做算术。
4. 药物 SMILES 不让模型写（容易错），用药名查 PubChem，人工确认。
5. 材料名照原文抄，附候选 `material_id`。字典里没有的新材料，人确认后才进 `material` 表。

**核对**：人对照 JSON 里的原文片段逐条看；核对人记入 `double_checked_by`，`extraction_mode='ai_prefill_verified'`，`extracted_by='claude-opus-5-5@extract_v1'`。

**原始响应**整份存到 `data/raw/extraction/{pub_id}.json`，原文片段留在这里，库里只存值和出处。

---

## 7. 扒曲线

**流程**：

1. AI 定位释放曲线图，读坐标轴范围、刻度、是否对数轴。
2. **把图例对应到 `form_label`**——这是最容易错的一步，必须在输出里显式给出对应关系。
3. 逐条曲线取点，有误差棒就一并取。
4. 脚本把取到的点画回原图做叠加图，存 `data/screenshots/{pub_id}_{form_label}_E1_overlay.png`。
5. 人看叠加图：对得上就 `digitize_overlay_ok=1`；对不上就用 WebPlotDigitizer 手扒。

**库里的硬约束**：非 WebPlotDigitizer 扒的曲线（即 AI 扒的），`digitize_overlay_ok` 不是 1 就不能标 `quality_flag='pass'`。schema 里有 CHECK，强行写会报错。

**参考水平**：PlotExtract（arXiv 2025，用的还是 Claude 3.5 Sonnet）在干净的两轴图上，取点精确率和召回率约 90%，坐标误差约 5%。释放曲线常见多条重叠、误差棒、对数时间轴，会比这更难。

**放量门槛**：试点里同一批曲线，**AI 与人工的逐点误差不大于两位人工之间的逐点误差**。两人各用 WebPlotDigitizer 扒一遍，就得到人与人的基线。

---

## 8. M1 试点怎么改

在原计划"20 篇双人录入"上加一路 AI：

1. **选文献**：20 篇里 8–10 篇选自 Bao 2025 已收录的文献，曲线就多一个外部金标准。
2. **三份独立录入**：人 A、人 B、AI 各录一份，分别存 `litdb_A.sqlite` / `litdb_B.sqlite` / `litdb_ai.sqlite`，三份用同一个 schema。
3. **逐字段比**：
   - 枚举字段要求完全一致。
   - 数值字段在单位换算后，相对误差 ≤ 1% 算一致。
   - 曲线按第 7 节逐点比。
   - A–B 一致率就是人的基线。
4. **同期做**：第 3.3 节的题录校准，以及对这 20 篇的全文分诊（AI 估的处方数和实际录入数对一对）。

**M1 判据（新增）**：

- 题录筛选 holdout 召回率 ≥ 95%。
- AI 与人工金标准（A、B 一致，或分歧经裁定）的字段一致率 ≥ 90%，且不明显低于 A–B 一致率。

两条都过，M2 改为"AI 预填 + 单人核对"；只过题录那条，M2 就只用 AI 筛选和分诊，录入仍双人。

---

## 9. 留痕与报告

| 什么 | 存在哪 |
|---|---|
| 每次筛选判定 | `screening_decision`（人、AI、裁定人分行） |
| 提示词 | `prompts/{screen_ta,screen_ft,extract,digitize}_vN.md`，改了就升版本，不覆盖 |
| AI 原始响应 | `data/raw/{screening,extraction}/` 下的 JSONL / JSON |
| 提取方式 | `publication.extraction_mode` / `extracted_by` |
| 扒曲线方式与核对 | `release_test.digitizer_tool` / `digitize_overlay_ok` / `digitize_checked_by` |

论文方法部分要报告：模型 ID、提示词全文（放附录）、校准集大小与 holdout 召回率 / 特异度、人工复核比例。PRISMA 漏斗图里标出 AI 参与的步骤。投稿前对照 Cochrane、Campbell 等机构 2025 年发布的 RAISE 指南（Responsible AI in Evidence Synthesis）检查一遍。

---

## 10. 模型与成本

- 默认用 **Claude Opus 5.5**（`claude-opus-5-5`），走 Message Batches API（价格五折、异步返回）。筛选标准放 system prompt 并开提示词缓存。
- 粗估：3000 篇题录筛选几十美元以内；几百篇全文提取 + 扒曲线几百美元以内。成本不是约束，人工核对的时间才是。
- 结果按 `custom_id = pub_id` 对回，Batch 结果不保证顺序。
- 同一提示词版本跑完一批就固定下来。模型升级要重跑校准集，不直接换。

---

## 11. 风险

| 风险 | 对策 |
|---|---|
| AI 漏筛 | 召回优先；拿不准判 `uncertain` 送全文；`exclude` 抽查 10%；holdout 不过 95% 不放量 |
| AI 编数（幻觉） | 每个值必须附原文片段；无依据不入库；人逐条核对 |
| 图例对错曲线 | 显式输出图例 ↔ `form_label` 对应；叠加图人工核对；CHECK 约束兜底 |
| 模型或提示词变动导致不可复现 | 固定模型 ID + 提示词版本号；存原始响应；换模型重跑校准 |
| 过度依赖 AI 自报置信度 | 只用于排序，不作阈值 |
| 出版商条款 | 只用开放获取全文和机构合法下载；不批量爬取；全文不公开 |
| 主线新意被已有数据集削弱 | 见第 1 节，组内讨论 Q1 定位 |

---

## 参考

- Cao et al. Automation of Systematic Reviews with Large Language Models (otto-SR). medRxiv 2025. https://www.medrxiv.org/content/10.1101/2025.06.13.25329541
- Bao, Kim, Kwok, Le Devedec, Allen. A dataset on formulation parameters and characteristics of drug-loaded PLGA microparticles. *Sci Data* 2025, 12, 364. https://www.nature.com/articles/s41597-025-04621-9
- Sharma et al. Diagnosing the Information Limits of In Vitro Drug Release from PLGA Microparticle Data. *Pharmaceutics* 2026, 18, 805. https://doi.org/10.3390/pharmaceutics18070805
- Polak & Morgan. Leveraging Vision Capabilities of Multimodal LLMs for Automated Data Extraction from Plots (PlotExtract). arXiv 2503.12326. https://arxiv.org/abs/2503.12326
- Abdulai. LLM-based extraction of nanoparticle design information（学位论文）, 2025. https://www.doria.fi/handle/10024/192924
- nanoMINER: Agent-based multimodal information extraction for nanomaterials. *npj Comput Mater* 2025. https://iclr.cc/virtual/2025/10000085
- Boetje & van de Schoot. The SAFE procedure: a practical stopping heuristic for active learning-based screening. *Syst Rev* 2024. https://www.ncbi.nlm.nih.gov/pmc/articles/PMC10908130/
