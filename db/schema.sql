-- ============================================================================
-- 聚合物递送系统文献数据库 schema (SQLite)
--
-- 覆盖剂型：聚合物纳米粒 / 微球 (NP/MP)、原位凝胶 (GEL)、微针 (MN)
-- 双终点：  体外释放曲线 (release_*)、体内靶器官蓄积 (invivo_*)
--
-- 设计原则：
--   1. 一篇文献 → 多个处方 → 多个组分 / 多次表征 / 多个实验 → 多个数据点
--      凡是"一对多"的，一律长表，绝不塞进宽表的 comp1/comp2/comp3 列
--   2. 录入是瓶颈，不是存储。能用枚举约束的地方都加 CHECK，防止
--      "PLGA" / "plga" / "PLGA 50:50" 三种写法同时存在
--   3. 所有单位在入库时就统一（时间→h，粒径→nm，浓度→μg/g），
--      原始值和原始单位另存一列备查
--   4. 每张表都留 source_* 字段记录数据出处（正文/表X/图Y），
--      方便三个月后回溯和二次核对
--   5. AI 参与的每一步（筛选、提取、扒曲线）都记到"模型 ID + 提示词版本"，
--      人和 AI 的判定分行存，才能算一致率、画带 AI 步骤的 PRISMA 漏斗
--      （流程见 docs/AI辅助筛选与提取.md）
--
-- 用法：  sqlite3 litdb.sqlite < schema.sql
-- ============================================================================

PRAGMA foreign_keys = ON;


-- ============================================================================
-- 1. 文献元数据
-- ============================================================================
CREATE TABLE publication (
    pub_id              INTEGER PRIMARY KEY,
    doi                 TEXT UNIQUE,
    pmid                TEXT,
    title               TEXT NOT NULL,
    first_author        TEXT,
    journal             TEXT,
    year                INTEGER,
    abstract            TEXT,   -- 检索导出时一并存，题录筛选直接读这一列
    source_db           TEXT,   -- 'pubmed' / 'wos' / 'openalex' / 'scholar'，多库命中用逗号分隔

    -- 全文获取（JATS XML 的提取准确率明显高于 PDF，能拿 XML 就拿 XML）
    fulltext_format     TEXT CHECK (fulltext_format IN ('jats_xml','pdf','html','unavailable')),
    fulltext_path       TEXT,   -- data/fulltext/ 下的相对路径

    -- 筛选漏斗留痕（对标 C 篇 Figure 1A，写方法学时直接画漏斗图）
    -- 这里只存最终状态；每位筛选人（含 AI）的逐条判定见 screening_decision
    screen_stage        TEXT CHECK (screen_stage IN
                          ('identified','screened','eligible','included','excluded')),
    exclude_reason      TEXT,   -- 用 screening_decision.exclude_reason 的同一套代码

    -- 录入过程管理
    extracted_by        TEXT,   -- 人：姓名缩写；AI：'模型ID@提示词版本'，如 'claude-opus-5-5@extract_v1'
    extracted_date      TEXT,
    extraction_mode     TEXT CHECK (extraction_mode IN
                          ('manual',                 -- 纯人工录入
                           'ai_prefill_verified',    -- AI 预填 + 人逐条核对（M2 起的目标模式）
                           'ai_only')),              -- 仅试点对比用，不进正式库
    double_checked_by   TEXT,   -- 双人录入核对，强烈建议至少抽查 20%
    notes               TEXT
);


-- ============================================================================
-- 1b. 筛选判定留痕（每位筛选人每个阶段一行，人和 AI 同表）
--     publication.screen_stage 只有最终状态，算不了 AI 的召回率，
--     也说不清"这篇是谁、凭什么排掉的"。这张表把每一次判定都留下来
-- ============================================================================
CREATE TABLE screening_decision (
    decision_id         INTEGER PRIMARY KEY,
    pub_id              INTEGER NOT NULL REFERENCES publication(pub_id) ON DELETE CASCADE,
    stage               TEXT NOT NULL CHECK (stage IN ('title_abstract','full_text')),

    reviewer            TEXT NOT NULL,     -- 人：姓名缩写；AI：模型 ID，如 'claude-opus-5-5'
    reviewer_type       TEXT NOT NULL CHECK (reviewer_type IN
                          ('human','ai','adjudicator')),   -- adjudicator = 分歧裁定人
    prompt_version      TEXT,              -- AI 专用，对应 prompts/ 下的文件名，如 'screen_ta_v3'

    decision            TEXT NOT NULL CHECK (decision IN ('include','exclude','uncertain')),
    -- 排除理由代码，与研究方案 4.3 / 4.4 逐条对应
    exclude_reason      TEXT CHECK (exclude_reason IN
                          ('review_or_nonprimary',         -- 综述 / 会议摘要 / 专利 / 学位论文
                           'not_polymer_carrier',          -- 脂质体、无机载体、树枝状大分子等
                           'not_delivery_system',          -- 与药物递送无关
                           'no_quantitative_endpoint',     -- 无 E1/E2/E3 定量数据
                           'data_not_extractable',         -- 只有定性描述或趋势图
                           'formulation_not_reproducible', -- 载体用量 / 投料量不明
                           'combination_drug',             -- 两种以上 API 共载
                           'duplicate',                    -- 同组同数据重复发表
                           'out_of_scope_date_language',   -- 年份或语种不符
                           'fulltext_unavailable',
                           'other')),
    confidence          REAL,              -- AI 自报 0–1；校准性差，只用于排序，不作判定阈值
    rationale           TEXT,              -- 判定理由，AI 须附原文句子

    -- 全文阶段 AI 分诊的附带输出，用于"数据密度高的先录"（见 v_extraction_queue）
    form_family_guess   TEXT CHECK (form_family_guess IN ('NP_MP','GEL','MN','OTHER','unclear')),
    endpoints_reported  TEXT,              -- 'E1' / 'E1,E2' / 'E3' ...
    n_formulations_est  INTEGER,           -- 估计的独立处方数
    data_locations      TEXT,              -- 'Fig 3a; Fig 4; Table 2'

    is_calibration      INTEGER NOT NULL DEFAULT 0,  -- 1 = 校准集（人和 AI 都筛过），用来算召回率
    calibration_split   TEXT CHECK (calibration_split IN ('dev','holdout')),  -- 只在 dev 上改提示词
    decided_at          TEXT,              -- ISO 日期
    notes               TEXT
);
CREATE INDEX idx_sd_pub ON screening_decision(pub_id, stage);
-- 同一人 / 同一模型同一提示词版本，对同一篇同一阶段只判一次（人的 prompt_version 为空）
CREATE UNIQUE INDEX uq_sd_once ON screening_decision
    (pub_id, stage, reviewer, COALESCE(prompt_version, ''));


-- ============================================================================
-- 2. 药物字典（API = active pharmaceutical ingredient）
--    一个药物在多篇文献中复用，所以单独成字典表
--    描述符用 RDKit 从 SMILES 批量算，不要手抄
-- ============================================================================
CREATE TABLE api (
    api_id              INTEGER PRIMARY KEY,
    api_name            TEXT NOT NULL UNIQUE,
    smiles              TEXT,             -- 唯一需要手工录入的字段
    cas                 TEXT,

    -- 以下全部由 RDKit 脚本从 smiles 自动生成，不手填
    mw                  REAL,             -- g/mol
    logp                REAL,             -- Crippen
    tpsa                REAL,             -- Å²
    hbd                 INTEGER,
    hba                 INTEGER,
    rotatable_bonds     INTEGER,
    aromatic_rings      INTEGER,
    heavy_atoms         INTEGER,
    fraction_csp3       REAL,

    -- 实测/查表值（RDKit 预测的 pKa 不可靠，优先用实验值）
    pka_acidic          REAL,
    pka_basic           REAL,
    melting_point_c     REAL,
    water_solubility_mg_ml REAL,
    logd_74             REAL,

    bcs_class           TEXT CHECK (bcs_class IN ('I','II','III','IV')),
    charge_at_ph74      TEXT CHECK (charge_at_ph74 IN
                          ('cationic','anionic','neutral','zwitterionic')),
    is_macromolecule    INTEGER DEFAULT 0, -- 多肽/蛋白/核酸=1，此时分子描述符无意义
    notes               TEXT
);


-- ============================================================================
-- 3. 材料字典（聚合物、表面活性剂、交联剂、配体……）
--    对标 A 篇的"31 种脂质"字典。关键是把材料的固有性质
--    （Mw、Tg、LA:GA）存一次，而不是每个处方重复录
-- ============================================================================
CREATE TABLE material (
    material_id         INTEGER PRIMARY KEY,
    material_name       TEXT NOT NULL,     -- 'PLGA 50:50 Resomer RG 504 H'
    material_class      TEXT NOT NULL CHECK (material_class IN
                          ('polymer','surfactant','crosslinker','ligand','lipid',
                           'plasticizer','cryoprotectant','solvent','other')),
    -- 聚合物骨架类型，建模时 one-hot 的就是这一列
    polymer_backbone    TEXT CHECK (polymer_backbone IN
                          ('PLGA','PLA','PGA','PCL','PEG','PLGA-PEG','chitosan',
                           'hyaluronic_acid','alginate','gelatin','PVA','PVP',
                           'poloxamer','PEI','PAMAM','cellulose_deriv','other','NA')),

    mw_da               REAL,              -- 重均分子量
    mw_range_low_da     REAL,              -- 文献只给范围时用这两列
    mw_range_high_da    REAL,
    la_ga_ratio         REAL,              -- 50:50 → 1.0；75:25 → 3.0
    end_group           TEXT CHECK (end_group IN ('ester','acid','amine','NA')),
    tg_c                REAL,              -- 玻璃化转变温度
    tm_c                REAL,              -- 熔点/相变温度
    hydrophobicity_logp REAL,
    degradation_weeks   REAL,              -- 体外降解半衰期，查表
    is_fda_approved     INTEGER DEFAULT 0,
    supplier            TEXT,
    notes               TEXT,

    UNIQUE (material_name, mw_da, la_ga_ratio)
);


-- ============================================================================
-- 4. 处方主表
--    一行 = 一个独立制剂（同一篇文献里换了任一参数就是新的一行）
-- ============================================================================
CREATE TABLE formulation (
    form_id             INTEGER PRIMARY KEY,
    pub_id              INTEGER NOT NULL REFERENCES publication(pub_id),
    api_id              INTEGER REFERENCES api(api_id),   -- 空白对照可为 NULL
    form_label          TEXT,              -- 文献里的名字，如 'F3'、'PTX-NP-2'

    dosage_form         TEXT NOT NULL CHECK (dosage_form IN
                          ('nanoparticle','microsphere','microcapsule',
                           'in_situ_gel','hydrogel','microneedle',
                           'nanofiber','implant','other')),
    -- 跨剂型建模的主分层键，见 features.md 第 6 节
    form_family         TEXT NOT NULL CHECK (form_family IN ('NP_MP','GEL','MN','OTHER')),

    is_drug_loaded      INTEGER NOT NULL DEFAULT 1,
    is_free_drug_control INTEGER NOT NULL DEFAULT 0,  -- 游离药对照组，算 EEF 的分母

    -- 投料比（可调参数，与实测载药量区分开）
    initial_drug_mg     REAL,
    initial_carrier_mg  REAL,
    initial_dm_ratio    REAL,              -- drug / matrix，可由上两列算出
    theoretical_dl_pct  REAL,

    source_location     TEXT,              -- 'Table 2' / 'Fig 3a' / 'Section 2.3'
    notes               TEXT
);
CREATE INDEX idx_form_pub ON formulation(pub_id);
CREATE INDEX idx_form_api ON formulation(api_id);


-- ============================================================================
-- 5. 处方组分明细（长表）
--    这张表是整个 schema 的核心。PLGA 单一载体、PLGA+壳聚糖包衣、
--    HA+PVP 微针基质，组分数都不一样，必须长表存，之后再加权物化成特征
--    （对标 A 篇的"摩尔加权 Tm / Mw"）
-- ============================================================================
CREATE TABLE formulation_component (
    comp_id             INTEGER PRIMARY KEY,
    form_id             INTEGER NOT NULL REFERENCES formulation(form_id) ON DELETE CASCADE,
    material_id         INTEGER NOT NULL REFERENCES material(material_id),

    role                TEXT NOT NULL CHECK (role IN
                          ('matrix','coating','surfactant_oil','surfactant_water',
                           'crosslinker','targeting_ligand','peg','porogen',
                           'cryoprotectant','other')),

    -- 用量：三种表达方式，录哪个填哪个，物化时按优先级取
    amount_mg           REAL,
    weight_fraction     REAL,              -- 0–1，占载体总重
    molar_fraction      REAL,              -- 0–1，多脂质/多聚合物共混时用
    conc_mg_ml          REAL,
    conc_wt_pct         REAL,              -- 凝胶常用：聚合物浓度 wt%

    ligand_density_molpct REAL,            -- 靶向配体专用
    notes               TEXT
);
CREATE INDEX idx_comp_form ON formulation_component(form_id);
CREATE INDEX idx_comp_mat  ON formulation_component(material_id);


-- ============================================================================
-- 6. 制备工艺
--    按剂型分段，不适用的列留 NULL。树模型能处理缺失，但 SHAP 解释时
--    必须按 form_family 分开看（见 features.md 第 6 节）
-- ============================================================================
CREATE TABLE process (
    process_id          INTEGER PRIMARY KEY,
    form_id             INTEGER NOT NULL UNIQUE REFERENCES formulation(form_id) ON DELETE CASCADE,

    method              TEXT CHECK (method IN
                          ('single_emulsion_ow','double_emulsion_wow','nanoprecipitation',
                           'spray_drying','microfluidics','electrospinning',
                           'solvent_casting','micromolding','thermal_gelation',
                           'ionic_gelation','photo_crosslinking','self_assembly','other')),

    -- --- NP / MP 专用 ---
    organic_solvent     TEXT CHECK (organic_solvent IN
                          ('DCM','acetone','ethyl_acetate','DMSO','acetonitrile',
                           'chloroform','ethanol','THF','mixed','none')),
    org_aq_ratio        REAL,
    homogenize_rpm      REAL,
    homogenize_power_w  REAL,
    homogenize_time_min REAL,
    sonication_time_min REAL,
    stir_speed_rpm      REAL,
    solvent_evap_temp_c REAL,
    solvent_evap_time_h REAL,

    -- --- 凝胶专用 ---
    gelation_mechanism  TEXT CHECK (gelation_mechanism IN
                          ('thermosensitive','ionic','pH','photo','enzymatic','none')),
    gelation_temp_c     REAL,
    gelation_time_min   REAL,
    crosslink_density   REAL,

    -- --- 微针专用：制备工艺（几何尺寸见 microneedle_geometry 表）---
    mn_type             TEXT CHECK (mn_type IN
                          ('dissolving','coated','hollow','solid','hydrogel_forming')),
    casting_method      TEXT CHECK (casting_method IN
                          ('vacuum','centrifugation','positive_pressure','manual','none')),
    casting_cycles      INTEGER,
    mold_material       TEXT,
    backing_material    TEXT,
    drying_temp_c       REAL,
    drying_time_h       REAL,
    drying_rh_pct       REAL,

    -- --- 通用后处理 ---
    is_lyophilized      INTEGER DEFAULT 0,
    cryoprotectant      TEXT,
    sterilization       TEXT,
    source_location     TEXT,
    notes               TEXT
);


-- ============================================================================
-- 7. 表征结果
--    与 formulation 基本 1:1，但留出"同一处方在不同介质中测粒径"的余地
-- ============================================================================
CREATE TABLE characterization (
    char_id             INTEGER PRIMARY KEY,
    form_id             INTEGER NOT NULL REFERENCES formulation(form_id) ON DELETE CASCADE,
    measure_condition   TEXT DEFAULT 'water',   -- water / PBS / serum / ...
    -- 同一处方可能有多条表征（不同介质、DLS 和 SEM 各测一次……）。
    -- 建模视图只取 is_primary = 1 的那一行，每个处方最多一行（见下方唯一索引）。
    -- 只有一条水相表征时就把它标成 1；有多条时按"NP 取 DLS、MP 取激光衍射或 SEM"事先选定
    is_primary          INTEGER NOT NULL DEFAULT 0,

    -- 粒径一律换算成 nm 存（微球的 μm × 1000），建模时取 log10
    size_nm             REAL,
    size_sd_nm          REAL,
    size_reported_value REAL,              -- 原始值
    size_reported_unit  TEXT CHECK (size_reported_unit IN ('nm','um','mm')),
    size_method         TEXT CHECK (size_method IN ('DLS','SEM','TEM','laser_diffraction','other')),

    pdi                 REAL,
    zeta_mv             REAL,
    zeta_sd_mv          REAL,

    ee_pct              REAL,              -- 包封率
    dl_pct              REAL,              -- 实测载药量
    drug_recovery_pct   REAL,

    morphology          TEXT CHECK (morphology IN
                          ('spherical','rod','cylinder','irregular','porous','core_shell','NA')),
    aspect_ratio        REAL,              -- 非球形时填，用于算 SA:V
    sa_v_ratio          REAL,              -- 表面积/体积，对标 B 篇，统一不同形状

    crystallinity       TEXT CHECK (crystallinity IN ('amorphous','crystalline','partial','NA')),
    -- 凝胶 / 微针专用
    gel_viscosity_pas   REAL,
    gel_modulus_pa      REAL,
    mn_mech_strength_n  REAL,
    mn_penetration_depth_um REAL,

    source_location     TEXT,
    notes               TEXT
);
CREATE INDEX idx_char_form ON characterization(form_id);
CREATE UNIQUE INDEX uq_char_primary ON characterization(form_id) WHERE is_primary = 1;


-- ============================================================================
-- 8a. 体外释放实验条件
--     A 篇的核心发现：释放介质温度和 pH 的重要性超过处方本身。
--     所以这些条件必须入模型做混杂校正，否则处方因素的 SHAP 全是假的
-- ============================================================================
CREATE TABLE release_test (
    test_id             INTEGER PRIMARY KEY,
    form_id             INTEGER NOT NULL REFERENCES formulation(form_id) ON DELETE CASCADE,

    apparatus           TEXT CHECK (apparatus IN
                          ('dialysis_bag','sample_and_separate','flow_through_USP4',
                           'USP1_basket','USP2_paddle','franz_cell','dialysis_cassette','other')),
    dialysis_mwco_kda   REAL,

    medium_type         TEXT CHECK (medium_type IN
                          ('PBS','SGF','SIF','acetate_buffer','tris','saline',
                           'plasma','serum','water','other')),
    medium_ph           REAL,
    medium_temp_c       REAL,
    medium_volume_ml    REAL,
    surfactant_in_medium TEXT,             -- 'SDS 0.5%' / 'Tween80 0.1%' / 'none'
    surfactant_pct      REAL,
    is_sink_condition   INTEGER,
    agitation_rpm       REAL,

    quantification      TEXT CHECK (quantification IN
                          ('HPLC','UV','LC_MS','fluorescence','scintillation','other')),

    -- 质量评估（对标 A 篇 quality appraisal）
    -- quality_flag 只判"读数可不可信"：原图可追溯、单位、图例对应、数字化质量。
    -- 不按动力学拟合优度判——双相、拟合差但读数准确的曲线照样可用（features.md §0）
    n_timepoints        INTEGER,
    has_error_bars      INTEGER,
    is_digitized        INTEGER DEFAULT 1, -- 1=从图扒的，0=表格里直接有
    digitizer_tool      TEXT DEFAULT 'WebPlotDigitizer',  -- AI 扒的填 '模型ID@提示词版本'
    digitize_overlay_ok INTEGER,           -- 1 = 扒出的点画回原图、人工看过叠加图确认无误
    digitize_checked_by TEXT,
    max_release_pct     REAL,              -- 观察窗内最大释放量：只作描述，不当"平台"、不作终点
    duration_h          REAL,              -- 文献报告的实验时长；末次有效测点以 release_point 为准
    time_unit_original  TEXT CHECK (time_unit_original IN ('s','min','h','day','week')),
    is_biphasic         INTEGER DEFAULT 0, -- A 篇把双相释放整条剔除；我们主分析不剔除，只作敏感性分析
    quality_flag        TEXT CHECK (quality_flag IN ('pass','borderline','fail')),
    quality_reason      TEXT,

    source_location     TEXT,
    notes               TEXT,

    -- 非 WebPlotDigitizer 扒的曲线（即 AI 扒的），没过回叠核对就不许标 pass
    CHECK (NOT (quality_flag = 'pass'
                AND is_digitized = 1
                AND COALESCE(digitizer_tool, 'WebPlotDigitizer') <> 'WebPlotDigitizer'
                AND COALESCE(digitize_overlay_ok, 0) <> 1))
);
CREATE INDEX idx_test_form ON release_test(form_id);


-- ============================================================================
-- 8b. 释放曲线数据点（长表）
--     B 篇就是以"每个时间点一行"直接建回归，所以这张表能直接喂模型
-- ============================================================================
CREATE TABLE release_point (
    point_id            INTEGER PRIMARY KEY,
    test_id             INTEGER NOT NULL REFERENCES release_test(test_id) ON DELETE CASCADE,

    time_h              REAL NOT NULL,     -- 统一换算成小时
    time_original       REAL,
    cum_release_pct     REAL NOT NULL,     -- 累积释放 %
    release_sd_pct      REAL,

    UNIQUE (test_id, time_h)
);
CREATE INDEX idx_point_test ON release_point(test_id);


-- ============================================================================
-- 8c. 动力学拟合结果
--     批量拟合 6 个模型后回写这张表，f2 / AIC 用于筛选和选模型
-- ============================================================================
CREATE TABLE release_kinetics (
    fit_id              INTEGER PRIMARY KEY,
    test_id             INTEGER NOT NULL REFERENCES release_test(test_id) ON DELETE CASCADE,
    model_name          TEXT NOT NULL CHECK (model_name IN
                          ('zero_order','first_order','higuchi','korsmeyer_peppas',
                           'weibull','reciprocal','hopfenberg')),
    param_1             REAL,              -- Weibull: alpha (尺度)
    param_2             REAL,              -- Weibull: beta  (形状)
    param_3             REAL,
    r_squared           REAL,
    rrmse               REAL,
    aic                 REAL,
    mae                 REAL,
    f2_similarity       REAL,              -- 只作描述。f₂ 本是比较两条溶出曲线相似性的指标，不作曲线纳入门槛
    is_best_fit         INTEGER DEFAULT 0,

    UNIQUE (test_id, model_name)
);


-- ============================================================================
-- 9a. 体内实验
--     control_study_id 自引用是算 EEF 的关键：必须能找到同一篇文献里
--     同剂量同时间点的游离药对照组
-- ============================================================================
CREATE TABLE invivo_study (
    study_id            INTEGER PRIMARY KEY,
    form_id             INTEGER NOT NULL REFERENCES formulation(form_id) ON DELETE CASCADE,
    control_study_id    INTEGER REFERENCES invivo_study(study_id),  -- 对应的游离药组

    species             TEXT CHECK (species IN ('mouse','rat','rabbit','dog','pig','monkey','human')),
    strain              TEXT,
    sex                 TEXT CHECK (sex IN ('M','F','mixed','NR')),
    body_weight_g       REAL,
    n_animals           INTEGER,

    disease_model       TEXT CHECK (disease_model IN
                          ('normal','orthotopic_tumor','subcutaneous_tumor','metastasis',
                           'inflammation','infection','arthritis','ischemia',
                           'neurodegenerative','diabetes','wound','other')),
    tumor_type          TEXT,

    admin_route         TEXT CHECK (admin_route IN
                          ('iv','sc','im','ip','po','in','it','transdermal','topical','ocular')),
    dose_mg_kg          REAL,
    dose_schedule       TEXT,              -- 'single' / 'q3d x 4'

    target_organ        TEXT CHECK (target_organ IN
                          ('brain','tumor','liver','spleen','lung','kidney','heart',
                           'joint','skin','intestine','lymph_node','plasma','other')),

    -- 检测方法是巨大的混杂因素：荧光强度和 HPLC 定量不可比，必须入模型
    detection_method    TEXT CHECK (detection_method IN
                          ('HPLC','LC_MS','fluorescence_imaging','radioactivity',
                           'ICP_MS','ELISA','other')),
    is_label_surrogate  INTEGER DEFAULT 0, -- 1 = 测的是染料/标记物而非药物本身

    quality_flag        TEXT CHECK (quality_flag IN ('pass','borderline','fail')),
    source_location     TEXT,
    notes               TEXT
);
CREATE INDEX idx_study_form ON invivo_study(form_id);


-- ============================================================================
-- 9b. 体内分布数据点（长表）
-- ============================================================================
CREATE TABLE invivo_point (
    ipoint_id           INTEGER PRIMARY KEY,
    study_id            INTEGER NOT NULL REFERENCES invivo_study(study_id) ON DELETE CASCADE,

    organ               TEXT NOT NULL,
    time_h              REAL NOT NULL,
    value               REAL NOT NULL,
    value_unit          TEXT NOT NULL CHECK (value_unit IN
                          ('pct_ID','pct_ID_per_g','ug_per_g','ng_per_g',
                           'ug_per_ml','fluorescence_au','ratio')),
    value_sd            REAL,

    UNIQUE (study_id, organ, time_h)
);
CREATE INDEX idx_ipoint_study ON invivo_point(study_id);


-- ============================================================================
-- 9c. 体内汇总指标（Y 变量就从这里取）
--     ID% 和 EEF 的定义照抄 C 篇；EEF 是比值，能消除药物本身和检测
--     方法的系统差异，是跨文献合并时最稳的终点
-- ============================================================================
CREATE TABLE invivo_metric (
    metric_id           INTEGER PRIMARY KEY,
    study_id            INTEGER NOT NULL REFERENCES invivo_study(study_id) ON DELETE CASCADE,
    organ               TEXT NOT NULL,

    id_pct              REAL,              -- 脑/瘤内药量 ÷ 注射剂量
    id_pct_per_g        REAL,
    auc_0t              REAL,
    cmax                REAL,
    tmax_h              REAL,

    eef                 REAL,              -- 纳米制剂器官药量 ÷ 游离药器官药量
    eef_basis           TEXT CHECK (eef_basis IN ('AUC','Cmax','single_timepoint')),
    eef_timepoint_h     REAL,

    targeting_index     REAL,              -- 靶器官 ÷ 肝脾，选填
    log10_eef           REAL,              -- = log10(max(eef, 0.01))，C 篇的标签变换

    UNIQUE (study_id, organ)
);


-- ============================================================================
-- 10. 微针几何（1:1 于 formulation，仅 form_family='MN' 时填）
--     字段清单对标 Liew 2026 (J Control Release 390:114505) Fig.1A。
--     该文 SHAP 结论：针的几何尺寸压倒性主导力学性能，聚合物和药物
--     特征贡献很小。所以微针这条线，几何必须录全，不能只记个针高
-- ============================================================================
CREATE TABLE microneedle_geometry (
    geo_id              INTEGER PRIMARY KEY,
    form_id             INTEGER NOT NULL UNIQUE REFERENCES formulation(form_id) ON DELETE CASCADE,

    -- 单针形状
    needle_shape        TEXT CHECK (needle_shape IN
                          ('cone','pyramid','conical_cylinder','pyramidal_cuboid',
                           'obelisk','cross_shape','pedestal','other')),
    base_shape          TEXT CHECK (base_shape IN ('square','round','hexagonal','other')),

    -- 单针尺寸
    needle_height_um    REAL,
    base_width_um       REAL,
    base_area_um2       REAL,
    tip_radius_um       REAL,     -- 缺失率常年 ~50%，但千万别删，见 features.md 缺失值分层处理
    single_needle_volume_um3 REAL,
    aspect_ratio        REAL,     -- 派生 = needle_height_um / base_width_um
    shape_ratio         REAL,     -- 复合形状中主体段高度 / 总高度

    -- 阵列排布
    inter_needle_spacing_um REAL, -- INS，针基边到边距离。失效力的第一重要特征
    pitch_um            REAL,     -- 针中心到中心距离
    mn_number_length    INTEGER,
    mn_number_width     INTEGER,
    mn_number_per_patch INTEGER,
    mn_array_area_cm2   REAL,
    needle_density_cm2  REAL,     -- 派生 = mn_number_per_patch / mn_array_area_cm2
    patch_length_mm     REAL,
    patch_width_mm      REAL,

    source_location     TEXT,
    notes               TEXT
);


-- ============================================================================
-- 11. 力学 / 穿透性能测试（微针专属的第三终点）
--     微针的递送效果有前置门槛：贴片扎不进皮肤，释放和蓄积都无从谈起。
--     所以 MN 线是"力学 → 释放 → 蓄积"三级串联，这张表存第一级
-- ============================================================================
CREATE TABLE mechanical_test (
    mech_id             INTEGER PRIMARY KEY,
    form_id             INTEGER NOT NULL REFERENCES formulation(form_id) ON DELETE CASCADE,

    test_type           TEXT NOT NULL CHECK (test_type IN
                          ('compression','insertion_parafilm','insertion_exvivo',
                           'insertion_invivo','dissolution_in_skin')),

    -- --- 压缩测试 ---
    compression_mode    TEXT CHECK (compression_mode IN ('axial','transverse')),
    rate_of_force_mm_s  REAL,
    failure_force_n     REAL,     -- 整阵列
    failure_force_per_needle_n REAL,  -- = failure_force_n / 针数，跨文献可比的那个
    max_force_n         REAL,
    height_reduction_pct REAL,

    -- --- Parafilm M 体外插入测试 ---
    parafilm_layers     INTEGER,  -- 穿透率的第一重要特征（负相关）
    insertion_force_n   REAL,
    holes_created_pct   REAL,

    -- --- 离体 / 在体皮肤插入 ---
    skin_model          TEXT CHECK (skin_model IN
                          ('porcine','human','mouse','rat','rabbit',
                           'guinea_pig','dog','rhesus_macaque','synthetic','other')),
    skin_insertion_pct  REAL,
    penetration_depth_um REAL,
    depth_method        TEXT CHECK (depth_method IN ('histology','OCT','dye_staining','confocal','other')),

    -- 质控。Liew 2026 因缺失 >70% 整体放弃了离体数据，你们要提前盯住这个比例
    is_digitized        INTEGER DEFAULT 0,
    quality_flag        TEXT CHECK (quality_flag IN ('pass','borderline','fail')),
    quality_reason      TEXT,
    source_location     TEXT,
    notes               TEXT
);
CREATE INDEX idx_mech_form ON mechanical_test(form_id);


-- ============================================================================
-- 12. 便捷视图
-- ============================================================================

-- 体外释放建模宽表骨架（每个时间点一行，对标 B 篇；任务 1 的对照模型用）
-- 表征只连 is_primary = 1 的一行，保证一个时间点只出一行
CREATE VIEW v_release_long AS
SELECT
    rp.point_id,
    rt.test_id,
    f.form_id,
    f.pub_id,
    f.form_family,
    f.dosage_form,
    a.api_name, a.mw AS drug_mw, a.logp AS drug_logp, a.tpsa AS drug_tpsa,
    f.initial_dm_ratio, f.theoretical_dl_pct,
    c.size_nm, c.pdi, c.zeta_mv, c.ee_pct, c.dl_pct, c.sa_v_ratio,
    rt.apparatus, rt.medium_ph, rt.medium_temp_c, rt.surfactant_pct, rt.agitation_rpm,
    rp.time_h,
    rp.cum_release_pct AS y_release_pct
FROM release_point rp
JOIN release_test   rt ON rt.test_id = rp.test_id
JOIN formulation    f  ON f.form_id  = rt.form_id
LEFT JOIN api       a  ON a.api_id   = f.api_id
LEFT JOIN characterization c ON c.form_id = f.form_id AND c.is_primary = 1
WHERE rt.quality_flag = 'pass';

-- 曲线级骨架（每条释放曲线 = 每个 test_id 一行；任务 1 主模型用）
-- 三个曲线特征终点（release_24h_pct、t50 区间、release_late_pct）由物化脚本
-- 从 release_point 计算后按 test_id 连回来（features.md §2.0），这里只给出
-- 处方特征、方法学条件和计算终点所需的测点概况
CREATE VIEW v_release_curve AS
WITH pts AS (
    SELECT test_id,
           COUNT(*)              AS n_points,
           MIN(time_h)           AS t_first_h,
           MAX(time_h)           AS t_last_h,      -- 末次有效测点，右截尾用它，不用 duration_h
           MAX(cum_release_pct)  AS max_obs_release_pct
    FROM release_point
    GROUP BY test_id
)
SELECT
    rt.test_id,
    f.form_id,
    f.pub_id,
    f.form_family,
    f.dosage_form,
    a.api_name, a.mw AS drug_mw, a.logp AS drug_logp, a.tpsa AS drug_tpsa,
    f.initial_dm_ratio, f.theoretical_dl_pct,
    c.size_nm, c.pdi, c.zeta_mv, c.ee_pct, c.dl_pct, c.sa_v_ratio,
    rt.apparatus, rt.dialysis_mwco_kda, rt.medium_type, rt.medium_ph, rt.medium_temp_c,
    rt.medium_volume_ml, rt.surfactant_pct, rt.agitation_rpm, rt.is_sink_condition,
    rt.duration_h, rt.is_biphasic, rt.is_digitized,
    pts.n_points, pts.t_first_h, pts.t_last_h, pts.max_obs_release_pct
FROM release_test rt
JOIN pts            ON pts.test_id = rt.test_id
JOIN formulation f  ON f.form_id   = rt.form_id
LEFT JOIN api     a ON a.api_id    = f.api_id
LEFT JOIN characterization c ON c.form_id = f.form_id AND c.is_primary = 1
WHERE rt.quality_flag = 'pass';

-- 体内蓄积建模宽表骨架（每个处方-器官一行，对标 C 篇）
CREATE VIEW v_invivo_wide AS
SELECT
    m.metric_id,
    f.form_id,
    f.pub_id,
    f.form_family,
    f.dosage_form,
    a.api_name, a.mw AS drug_mw, a.logp AS drug_logp, a.tpsa AS drug_tpsa,
    c.size_nm, c.pdi, c.zeta_mv, c.ee_pct, c.dl_pct,
    s.species, s.disease_model, s.admin_route, s.dose_mg_kg,
    s.target_organ, s.detection_method, s.is_label_surrogate,
    m.organ,
    m.id_pct,
    m.eef,
    m.log10_eef AS y_log_eef
FROM invivo_metric m
JOIN invivo_study  s ON s.study_id = m.study_id
JOIN formulation   f ON f.form_id  = s.form_id
LEFT JOIN api      a ON a.api_id   = f.api_id
LEFT JOIN characterization c ON c.form_id = f.form_id AND c.is_primary = 1
WHERE s.quality_flag = 'pass';

-- 微针力学建模宽表骨架（每次力学测试一行，对标 Liew 2026）
CREATE VIEW v_mechanical_wide AS
SELECT
    mt.mech_id,
    f.form_id,
    f.pub_id,
    p.mn_type,
    a.mw AS drug_mw, a.logp AS drug_logp,
    f.theoretical_dl_pct AS drug_conc_pct,
    g.needle_shape, g.base_shape,
    g.needle_height_um, g.base_width_um, g.base_area_um2, g.tip_radius_um,
    g.single_needle_volume_um3, g.aspect_ratio,
    g.inter_needle_spacing_um, g.pitch_um,
    g.mn_number_per_patch, g.mn_array_area_cm2, g.needle_density_cm2,
    mt.test_type, mt.compression_mode, mt.rate_of_force_mm_s,
    mt.parafilm_layers, mt.insertion_force_n, mt.skin_model,
    mt.failure_force_per_needle_n AS y_failure_force,
    mt.holes_created_pct          AS y_holes_pct,
    mt.penetration_depth_um       AS y_depth_um
FROM mechanical_test mt
JOIN formulation f ON f.form_id = mt.form_id
LEFT JOIN microneedle_geometry g ON g.form_id = f.form_id
LEFT JOIN process p ON p.form_id = f.form_id
LEFT JOIN api     a ON a.api_id  = f.api_id
WHERE f.form_family = 'MN' AND mt.quality_flag = 'pass';

-- 录入进度看板
CREATE VIEW v_progress AS
SELECT
    p.screen_stage,
    COUNT(DISTINCT p.pub_id)  AS n_pubs,
    COUNT(DISTINCT f.form_id) AS n_formulations,
    COUNT(DISTINCT rt.test_id) AS n_release_curves,
    COUNT(DISTINCT s.study_id) AS n_invivo_studies
FROM publication p
LEFT JOIN formulation  f  ON f.pub_id  = p.pub_id
LEFT JOIN release_test rt ON rt.form_id = f.form_id
LEFT JOIN invivo_study s  ON s.form_id  = f.form_id
GROUP BY p.screen_stage;

-- AI 筛选校准：在校准集上拿 AI 和人工金标准比，按模型 × 提示词版本 × 数据划分出数
--   金标准 = 裁定人的判定；没有裁定时取两位人工一致的判定；人工有分歧又没裁定的不计
--   AI 判 uncertain 会送人看，所以算作"召回"
--   放量门槛：holdout 上 recall ≥ 0.95（见 docs/AI辅助筛选与提取.md 第 3 节）
CREATE VIEW v_screening_recall AS
WITH human AS (
    SELECT pub_id, stage,
           MAX(CASE WHEN reviewer_type = 'adjudicator' THEN decision END) AS adj,
           MIN(CASE WHEN reviewer_type = 'human' THEN decision END)       AS h_min,
           MAX(CASE WHEN reviewer_type = 'human' THEN decision END)       AS h_max
    FROM screening_decision
    WHERE is_calibration = 1
    GROUP BY pub_id, stage
),
gold AS (
    SELECT pub_id, stage,
           COALESCE(adj, CASE WHEN h_min = h_max THEN h_min END) AS gold
    FROM human
)
SELECT
    ai.stage,
    ai.reviewer                                        AS model,
    ai.prompt_version,
    ai.calibration_split                               AS split,
    COUNT(*)                                           AS n_records,
    SUM(g.gold = 'include')                            AS n_gold_include,
    SUM(g.gold = 'include' AND ai.decision <> 'exclude') AS n_caught,
    ROUND(1.0 * SUM(g.gold = 'include' AND ai.decision <> 'exclude')
          / NULLIF(SUM(g.gold = 'include'), 0), 3)     AS recall,
    ROUND(1.0 * SUM(g.gold = 'exclude' AND ai.decision = 'exclude')
          / NULLIF(SUM(g.gold = 'exclude'), 0), 3)     AS specificity,
    ROUND(1.0 * SUM(ai.decision = 'exclude') / COUNT(*), 3) AS auto_exclude_rate  -- 省下的人工量
FROM screening_decision ai
JOIN gold g ON g.pub_id = ai.pub_id AND g.stage = ai.stage
WHERE ai.reviewer_type = 'ai'
  AND ai.is_calibration = 1
  AND g.gold IN ('include', 'exclude')
GROUP BY ai.stage, ai.reviewer, ai.prompt_version, ai.calibration_split;

-- 录入队列：全文阶段 AI 判纳入、还没录的文献，按估计处方数从多到少排
--   （研究方案风险表："一篇含 6 个处方的比含 1 个的划算 6 倍"）
--   同一篇有多个 AI 版本时取最新一次判定
CREATE VIEW v_extraction_queue AS
WITH latest AS (
    SELECT sd.*,
           ROW_NUMBER() OVER (PARTITION BY sd.pub_id
                              ORDER BY sd.decided_at DESC, sd.decision_id DESC) AS rn
    FROM screening_decision sd
    WHERE sd.stage = 'full_text' AND sd.reviewer_type = 'ai'
)
SELECT
    p.pub_id, p.doi, p.first_author, p.year, p.title,
    p.fulltext_format,
    l.form_family_guess,
    l.endpoints_reported,
    l.n_formulations_est,
    l.data_locations
FROM publication p
JOIN latest l ON l.pub_id = p.pub_id AND l.rn = 1
WHERE l.decision = 'include'
  AND COALESCE(p.screen_stage, '') <> 'excluded'
  AND p.extracted_by IS NULL
ORDER BY l.n_formulations_est DESC NULLS LAST;
