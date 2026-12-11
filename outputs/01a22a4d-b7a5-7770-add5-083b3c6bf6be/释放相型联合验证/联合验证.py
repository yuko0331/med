"""重跑按论文留出的 XGBoost 双终点回归、直接分类和随机森林精细相型，输出逐处方结果和汇总 JSON。

用法：python 联合验证.py --results 既有结果目录 --data-root 原项目根目录 --out 新结果.json
依赖 numpy、scikit-learn、xgboost、openpyxl，以及既有结果目录中的三个训练脚本。
"""
import argparse
import csv
import importlib.util
import json
import re
from collections import Counter, defaultdict
from pathlib import Path
from types import SimpleNamespace

import numpy as np
from sklearn.feature_extraction import DictVectorizer

SEED = 20261130
REPEATS = 10000


def module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def index(rows, key):
    mapping = {r[key]: r for r in rows}
    assert len(mapping) == len(rows)
    return mapping


def grade(q24, q168):
    if q24 >= 80:
        return "A"
    return "B" if q168 >= 80 else "C"


def regress(held, training_pool, tests, ep):
    # 复用原回归数据池，额外屏蔽只有区间标签的留出处方指纹。
    barred = {r["fingerprint"] for r in training_pool if r["paper"] == held}
    barred.update(r["fingerprint"] for r in tests)
    train = [r for r in training_pool if r["paper"] != held and r["fingerprint"] not in barred]
    preds = {r["id"]: {} for r in tests}
    counts = {}
    for h in ep.HOURS:
        tr = [r for r in train if h in r["obs"]]
        vec = DictVectorizer(sparse=False, dtype=np.float32)
        a = vec.fit_transform([r["X"] for r in tr])
        b = vec.transform([r["X"] for r in tests])
        values = ep.xgb_predict(a, np.array([r["obs"][h]["y"] for r in tr]), b)
        for r, value in zip(tests, values):
            preds[r["id"]][h] = float(np.clip(value, 0, 100))
        counts[h] = len(tr)
    return preds, counts


def uncertainty(rows):
    # 同一轮在所有方法中抽相同论文，同时保留论文内的全部处方。
    groups = defaultdict(list)
    for row in rows:
        groups[row["paper"]].append(row)
    grouped = np.array([[len(rs), sum(r["joint"] for r in rs), sum(r["direct_joint"] for r in rs),
                         sum(r["major_joint"] for r in rs)] for _, rs in sorted(groups.items())])
    rng = np.random.default_rng(SEED)
    sampled = grouped[rng.integers(0, len(grouped), (REPEATS, len(grouped)))].sum(axis=1)
    n, j, d, b = sampled.T
    return [np.quantile(v, [.025, .975]).tolist() for v in (j/n, d/n, (j-d)/n, (j-b)/n)]


def main(root, project):
    ref_path = root / "论文留出验证/按论文留出评估.py"
    ref = module("formula_reference", ref_path)
    ep = module("endpoint_validation", root / "凝胶释放量验证/凝胶释放量评估.py")
    clf = module("classification_validation", root / "XGBoost对照/XGBoost论文留出评估.py")
    a = SimpleNamespace(wide=root/"处方对齐/处方对齐宽表.csv",
                        components=project/"data/processed/lc_wide_v1/components_wt_long.csv",
                        curves=root/"原图复核/wide_release.csv", alignment=root/"处方对齐/相态_流变_释放处方对齐宽表.xlsx",
                        eligibility=root/"论文留出验证/论文留出预测结果.xlsx",
                        reference_script=ref_path, studies=project/"data/processed/lc_total_v1/studies.csv")
    gold, _ = ref.parse(a)
    recipes, _, curves, _ = ep.parts(a)
    pool = ep.select_curves(recipes, curves)
    clas = index(ep.sheet(root/"XGBoost对照/XGBoost与随机森林_论文留出对照.xlsx","逐处方对照"),"处方ID")
    previous = index(ep.sheet(root/"凝胶释放量验证/液晶凝胶_24小时与7天释放量验证.xlsx","处方双点预测"),"处方ID")
    assert set(previous) == {r["id"] for r in pool}
    # 检查每条用于标签的原始曲线与处方、材料状态和试验类型的关系。
    with a.curves.open(encoding="utf-8-sig", newline="") as f:
        raw = index(list(csv.DictReader(f)), "curve_id")
    sources = defaultdict(list)
    for row in ep.sheet(a.alignment, "释放明细"):
        if row["计入实测"] and row["原档位"] in ("A", "B", "C"):
            cid = row["释放曲线ID"]
            assert cid == row["本表主曲线ID"]
            curve = raw[cid]
            if curve["comp_state"] in ep.ELIGIBLE and curve["control_guess"] != "True" and not re.search(
                    r"\bex[ -]?vivo\b|\bin[ -]?vivo\b|permeation through skin", row["实验名称"] or "", re.I):
                assert row["研究ID"] == curve["study_id"]
                sources[row["处方ID"]].append((row["原档位"], cid))
    by_paper = defaultdict(list)
    excluded = []
    for r in gold:
        if not (r["phase"] and r["release"]):
            continue
        rid = r["id"]
        f, c = recipes[rid], clas[rid]
        assert (c["论文分组键"], c["真实释放"], c["真实精细相型"]) == (r["paper"], r["release"], r["phase"])
        assert f["paper"] == r["paper"] and r["fingerprint"] == f["fingerprint"]
        if f["is_lc"] and f["load"] > 0 and sources[rid]:
            assert {v for v, _ in sources[rid]} == {r["release"]}
            by_paper[r["paper"]].append(r)
        else:
            excluded.append([rid,r["paper"],r["label"],f["registry_state"],r["release"],r["phase"],
                             "无符合凝胶或前体体外释放口径的判档曲线"])
    records, folds = [], []
    for paper, tests in sorted(by_paper.items()):
        numeric, ns = regress(paper, pool, [recipes[r["id"]] for r in tests], ep)
        rf, nrf = ref.fold(paper, gold)
        dx, _ = clf.run_fold(paper, gold)
        train_n = {z[1]:z[2] for z in nrf}
        folds.append([paper,len(tests),ns[24],ns[168],train_n["release"],train_n["phase"]])
        for r in tests:
            rid = r["id"]
            q24, q168 = [numeric[rid][h] for h in ep.HOURS]
            ordered = (q24, q168) if q24 <= q168 else ((q24+q168)/2,)*2
            pred = grade(*ordered)
            direct, phase = dx[rid]["release"]["xgb"], rf[rid]["phase"]["pred"]
            majority = rf[rid]["release"]["base"]
            joint_mode = rf[rid]["phase"]["pairbase"]
            assert (direct, phase) == (clas[rid]["XGBoost释放"],clas[rid]["随机森林精细相型"])
            ref24 = ref168 = None
            same = False
            if rid in previous:
                p = previous[rid]
                assert p["论文分组键"] == paper
                np.testing.assert_allclose([q24, q168, *ordered], [p[k] for k in (
                    "XGB 独立Q24 %","XGB 独立Q168 %","XGB 保序Q24 %","XGB 保序Q168 %")], rtol=0, atol=1e-6)
                ref24, ref168 = p["Q24 参考值 %"], p["Q168 参考值 %"]
                same = bool(p["同曲线双参考值"])
                if same:
                    assert p["Q24 参考曲线"] == p["Q168 参考曲线"] and grade(ref24,ref168) == r["release"]
            phit = phase == r["phase"]
            records.append(dict(id=rid,paper=paper,label=r["label"],state=recipes[rid]["registry_state"],
                                load=r["load"],truth=r["release"],real_phase=r["phase"],reg=pred,direct=direct,
                                phase=phase,q24=ordered[0],q168=ordered[1],ref24=ref24,ref168=ref168,
                                prev=rid in previous,same=same,rhit=int(pred==r["release"]),
                                dhit=int(direct==r["release"]),phit=int(phit),joint=int(phit and pred==r["release"]),
                                direct_joint=int(phit and direct==r["release"]),majority=majority,
                                major_joint=int(phit and majority==r["release"]),pairbase=int(joint_mode==[r["release"],r["phase"]]),
                                curves=" | ".join(sorted({cid for _,cid in sources[rid]}))))
    records.sort(key=lambda r:(r["paper"],r["id"]))
    assert len(records) == len({r["id"] for r in records})
    summaries, recalls, paired, continuous, by_paper_out = [], [], [], [], []
    subsets = [("全部合格处方", records),("原双点模型有预测", [r for r in records if r["prev"]]),
               ("同一曲线有双点实测", [r for r in records if r["same"]])]
    for title, rows in subsets:
        n = len(rows)
        papers = len({r["paper"] for r in rows})
        ci = uncertainty(rows)
        for j, (method, hit, dual) in enumerate([("双点回归判档＋随机森林","rhit","joint"),("直接分类＋随机森林","dhit","direct_joint")]):
            hj = sum(r[dual] for r in rows)
            summaries.append([title,method,n,papers,sum(r[hit] for r in rows),sum(r["phit"] for r in rows),hj,hj/n,*ci[j]])
            for c in "ABC":
                sub = [r for r in rows if r["truth"] == c]
                k = sum(r[hit] for r in sub)
                recalls.append([title,method,c,len(sub),sum(r["reg" if j==0 else "direct"]==c for r in rows),k,
                                k/len(sub) if sub else None,sum(r[dual] for r in sub)])
        base = sum(r["major_joint"] for r in rows)
        summaries.append([title,"训练折多数释放档＋随机森林",n,papers,sum(r["majority"]==r["truth"] for r in rows),
                          sum(r["phit"] for r in rows),base,base/n,None,None])
        base = sum(r["pairbase"] for r in rows)
        summaries.append([title,"训练折最常见释放与精细相型组合",n,papers,None,None,base,base/n,None,None])
        c = Counter((r["joint"],r["direct_joint"]) for r in rows)
        paired.append([title,n,papers,c[1,1],c[1,0],c[0,1],c[0,0],(c[1,0]-c[0,1])/n,*ci[2],
                       (sum(r["joint"]-r["major_joint"] for r in rows))/n,*ci[3]])
    same = subsets[-1][1]
    for h in (24,168):
        errors = [abs(r[f"q{h}"]-r[f"ref{h}"]) for r in same]
        continuous.append([f"{h} h",len(same),float(np.mean(errors)),None,None,None])
    for tol in (10,20):
        both = [r for r in same if all(abs(r[f"q{h}"]-r[f"ref{h}"])<=tol for h in (24,168))]
        continuous.append(["双点均在误差范围",len(same),None,tol,len(both),sum(r["phit"] for r in both)])
    for fold in folds:
        sub = [r for r in records if r["paper"]==fold[0]]
        by_paper_out.append([*fold,*[sum(r[k] for r in sub) for k in ("rhit","dhit","phit","joint","direct_joint","major_joint")]])
    cols = ["id","paper","label","state","load","prev","same","ref24","ref168","q24","q168","truth","reg","direct",
            "real_phase","phase","rhit","dhit","phit","joint","direct_joint","majority","major_joint","pairbase","curves"]
    info = [
        ["目标和样本","在一篇新论文的同一处方上同时预测释放 A/B/C 和唯一报告的精细相型。宽表须有完整质量组成和正载药量，同一处方的已判档记录必须给出一个一致的档位。每个处方只计一次。"],
        ["释放定义","累计释放均值首次达到 80% 的时间：A 为不超过 24 h，B 为超过 24 h 且不超过 168 h，C 为至 168 h 仍低于 80%。未达标且观察提前结束的曲线不能单独确认为 C。"],
        ["释放预测","按各时间点有参考值的液晶凝胶和前体独立拟合两个 XGBoost 回归器。各预测限制于 0–100%，若先高后低则取两点平均。按 80% 判档。直接分类使用较广处方库内有唯一释放档的处方。"],
        ["精细相型","随机森林使用较广处方库中精细相型明确的记录。两套释放方法共享同一份相型预测；模型输入仅为组分、配比和载药量。论文、实测相态、流变和释放实验条件均未作为输入。"],
        ["论文划分","按 DOI 或研究 ID 整篇留出，各头只在训练折拟合组分词表。每个模型剔除其他论文中与该折测试处方配比指纹一致的记录；新纳入的只有档位标签的处方也参与回归训练集去重。"],
        ["模型设置","XGBoost 使用 160 轮、树深 3、学习率 0.05。随机森林 160 棵树、最小叶节点 3、每次分裂候选特征比例 0.7。全部沿用此前评估的固定配置。"],
        ["剂型和评估范围","纳入液晶研究中有凝胶或前体体外释放判档证据的载药处方。排除对照、离体和体内实验。即使无合格定点读数，有确定释放档位的处方仍可评价分类。"],
        ["参考证据","H、I 列为原有合格定点读数；G 列标明是否来自同一条曲线。逐处方最后一列为支持真实档位的合格曲线，可在原处方对齐表的释放明细中按曲线 ID 定位图号及来源。"],
        ["对照和指标","严格双命中要求同一处方的释放档位和精细相型同时正确。两项基线分别使用训练折多数释放档搭配同一相型模型，以及训练折最常见的真实标签组合。"],
        ["区间与差值","按论文为单位配对、有放回重抽 10000 次，种子 20261130。区间是已取得的留出预测在论文抽样下的百分位区间，未计入重新选模型的不确定性。所有总命中率按处方计。"],
        ["连续双点","同一条曲线实测两点的处方另算两点的平均绝对误差。10 和 20 个百分点是描述性误差范围，可与精细相型一起核对。"],
    ]
    def tab(name, code, headers, rows):
        return dict(name=name,table=code,rows=[headers,*rows])
    return [
        tab("联合结果","Summary",["范围","方法","处方数","论文数","释放正确","相型正确","两项均正确","双命中率","区间下限","区间上限"],summaries),
        tab("逐处方预测","Predictions",["处方ID","论文分组键","处方名","剂型","载药量 wt%","原双点模型有预测","同曲线双参考值","Q24 参考值 %","Q168 参考值 %","预测 Q24 %","预测 Q168 %","真实释放","回归判档","直接判档","真实精细相型","预测精细相型","回归判档正确","直接判档正确","相型正确","回归双命中","直接双命中","训练折多数档","多数档＋相型双命中","常见组合双命中","判档曲线 ID"],
            [[int(r[k]) if k in ("prev","same") else r[k] for k in cols] for r in records]),
        tab("配对差异","Paired",["范围","处方数","论文数","两路线均命中","仅回归路线命中","仅直接路线命中","两路线均未双命中","双命中率差","差值下限","差值上限","相对多数档路线差","多数档差值下限","多数档差值上限"],paired),
        tab("各档召回","Recalls",["范围","方法","真实档位","真实处方数","预测该档数","该档预测正确","该档召回率","该档双命中数"],recalls),
        tab("同曲线连续误差","Continuous",["指标","同曲线双点处方数","平均绝对误差（百分点）","允许误差（百分点）","双点均达标","双点达标且相型正确"],continuous),
        tab("逐篇核查","Folds",["留出论文","测试处方数","Q24 训练数","Q168 训练数","直接判档训练数","精细相型训练数","回归判档正确","直接判档正确","相型正确","回归双命中","直接双命中","多数档＋相型双命中"],by_paper_out),
        tab("范围外双标签","Exclusions",["处方ID","论文分组键","处方名","剂型","真实释放","真实精细相型","排除原因"],excluded),
        tab("方法与口径","Methods",["项目","说明"],info)]


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    for k in ("results","data-root","out"):
        p.add_argument("--"+k,type=Path,required=True)
    args = p.parse_args()
    tabs = main(args.results,args.data_root)
    with args.out.open("x",encoding="utf-8") as f:
        json.dump(tabs,f,ensure_ascii=False,allow_nan=False)
    for t in (tabs[0],tabs[2],tabs[3],tabs[4]):
        print(t["name"],t["rows"][1:7])

