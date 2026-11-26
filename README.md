# 聚合物递送系统 · 文献挖掘与机器学习

从公开文献构建结构化处方-性能数据库，用机器学习解析影响药物递送效果的关键处方因素。

**状态**：方案设计阶段，数据库 schema 已就绪，尚未开始文献录入。

---

## 文档

| 文件 | 内容 |
|---|---|
| [docs/研究方案.md](docs/研究方案.md) | 研究问题、假设、范围、技术路线、里程碑、风险 —— **先读这个** |
| [docs/features.md](docs/features.md) | 三个建模任务的特征表、可调性分级、编码规则、CV 方案；曲线特征终点、混合效应方差分解、TabPFN、主动学习闭环（§2.0、§13–15） |
| [docs/文献速览.md](docs/文献速览.md) | 四篇参考文献的方法学拆解与对比 |
| [docs/AI辅助筛选与提取.md](docs/AI辅助筛选与提取.md) | AI 筛选、全文分诊、预填提取、扒曲线的流程、校准门槛与留痕规则 |
| [docs/方案审查记录.md](docs/方案审查记录.md) | 2026-11-25 外部方法学审稿与文献核查：每条问题的来源、核实情况、改在哪；附工具链调用示例与环境清单 |
| [db/schema.sql](db/schema.sql) | SQLite 建库脚本，16 张表 + 7 个视图 |

## 目录结构

```
med/
├── db/
│   ├── schema.sql          建库脚本
│   └── litdb.sqlite        数据库（当前为空）
├── docs/                   方案与规范
├── data/
│   ├── fulltext/           全文（JATS XML / PDF），按 pub_id 命名，不随数据库公开
│   ├── raw/                曲线 CSV、AI 原始响应（screening/、extraction/）
│   ├── screenshots/        原图截图与 AI 扒点叠加图，供复核
│   └── processed/          物化后的建模宽表
├── prompts/                AI 提示词，按版本存，改了就升版本号（待建）
├── src/                    脚本（待建）
└── results/                模型输出与图表
```

## 快速开始

重建空库：

```bash
cd /Users/yuko/xxcode/med && rm -f db/litdb.sqlite && sqlite3 db/litdb.sqlite < db/schema.sql
```

查看录入进度：

```bash
sqlite3 -header -column /Users/yuko/xxcode/med/db/litdb.sqlite "SELECT * FROM v_progress;"
```

查看 AI 筛选校准结果（召回率 / 特异度 / 省下的人工量）：

```bash
sqlite3 -header -column /Users/yuko/xxcode/med/db/litdb.sqlite "SELECT * FROM v_screening_recall;"
```

查看录入队列（AI 全文分诊后，按估计处方数排序）：

```bash
sqlite3 -header -column /Users/yuko/xxcode/med/db/litdb.sqlite "SELECT * FROM v_extraction_queue;"
```

查看表结构：

```bash
sqlite3 /Users/yuko/xxcode/med/db/litdb.sqlite ".schema formulation"
```

## 三条研究线

| 线 | 剂型 | 终点 | 优先级 |
|---|---|---|---|
| 主线 | 聚合物纳米粒 / 微球 | 体外释放曲线 → 体内靶器官蓄积 | P0 |
| 支线 | 聚合物微针阵列贴片 | 力学 → 穿透 → 释放（三级串联） | P1 |
| 暂缓 | 原位凝胶 / 纳米纤维 / 植入剂 | 同主线 | P2 |

三条线共用一套 schema，`formulation.form_family` 字段负责分流。**不同线分别建模，不要混在一个模型里**——原因见 features.md 第 7 节。

## 参考文献

1. Yanes et al. *Digital Discovery* **2025**, 4, 2983–2993. 脂质体体外释放，SQLite + 动力学拟合 + 聚类分类
2. Bannigan et al. *Nat Commun* **2023**, 14, 35. 聚合物长效注射剂，嵌套分组 CV + 湿实验验证
3. Qiu et al. *Cell Biomaterials* **2025**, 1, 100130. 脑靶向递送，EEF 终点 + 贝叶斯优化闭环
4. Liew et al. *J Control Release* **2026**, 390, 114505. 微针力学性能，缺失值分层处理 + 几何特征主导

方法学细节见 [docs/文献速览.md](docs/文献速览.md)。

## 下一步

- [ ] 组内讨论定稿研究方案，**含 Q1 定位**（主线已有 Bao 2025 公开数据集，见研究方案第 1 节末）
- [ ] 试检索确认命中量级（PubMed E-utilities + OpenAlex，按 DOI 去重）
- [ ] AI 题录筛选校准：每条线 300 篇，两人筛 + 裁定，holdout 召回率 ≥ 95% 才放量
- [ ] 录入前 20 篇试点：人 A / 人 B / AI 三方独立录入，其中 8–10 篇选自 Bao 2025 已收录文献
- [ ] 根据试点结果决定是否调整 schema，以及 M2 是否改为 AI 预填 + 单人核对
