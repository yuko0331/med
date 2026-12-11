"""仅从处方预测凝胶及前体的体外释放，按论文逐篇留出，生成可复核的结果 JSON。
用法：python 释放单任务验证.py --results 结果总目录 --data-root 原项目 --out 输出.json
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
import xgboost as xgb
from sklearn.ensemble import RandomForestClassifier
from sklearn.feature_extraction import DictVectorizer
from sklearn.metrics import confusion_matrix

SEED = 20261130
CLASSES = "ABC"
HOURS = (24, 168)
METHODS = ("训练折多数档", "直接 XGBoost", "类别平衡 XGBoost", "随机森林", "两道阈值 XGBoost", "两道阈值 XGBoost＋部分标签")
EXCLUDED_ASSAY = re.compile(r"\bex[ -]?vivo\b|\bin[ -]?vivo\b|permeation through skin", re.I)


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def get_data(root, project):
    ep = load("release_endpoint", root/"凝胶释放量验证/凝胶释放量评估.py")
    a = SimpleNamespace(wide=root/"处方对齐/处方对齐宽表.csv",
                        components=project/"data/processed/lc_wide_v1/components_wt_long.csv",
                        curves=root/"原图复核/wide_release.csv", alignment=root/"处方对齐/相态_流变_释放处方对齐宽表.xlsx",
                        eligibility=root/"论文留出验证/论文留出预测结果.xlsx",
                        reference_script=root/"论文留出验证/按论文留出评估.py",
                        studies=project/"data/processed/lc_total_v1/studies.csv")
    recipes, _, _, _ = ep.parts(a)
    with a.curves.open(encoding="utf-8-sig", newline="") as f:
        raw = {r["curve_id"]:r for r in csv.DictReader(f)}
    obs = defaultdict(list)
    used = set()
    for r in ep.sheet(a.alignment, "释放明细"):
        if not r["计入实测"] or r["处方ID"] not in recipes:
            continue
        rid, cid = r["处方ID"], r["释放曲线ID"]
        f, c = recipes[rid], raw[cid]
        if not (f["is_lc"] and f["load"] > 0 and c["comp_state"] in ep.ELIGIBLE):
            continue
        if c["control_guess"] == "True" or EXCLUDED_ASSAY.search(r["实验名称"] or ""):
            continue
        assert cid == r["本表主曲线ID"] and cid not in used and f["sid"] == c["study_id"]
        used.add(cid)
        obs[rid].append(r)
    previous = {r["处方ID"] for r in ep.sheet(root/"释放相型联合验证/液晶凝胶_释放与精细相型联合验证.xlsx","逐处方预测")}
    # 每个时间点仅使用明确阈值证据；数值读数或区间跨越 80% 时均不单独推定。
    rows, audit = [], []
    for rid, curves in sorted(obs.items()):
        f = recipes[rid]
        evidence = {h:set() for h in HOURS}
        grades = set()
        src = []
        for c in curves:
            g = c["原档位"]
            if g in tuple(CLASSES):
                grades.add(g)
                src.append(c["释放曲线ID"])
                evidence[24].add(int(g == "A"))
                evidence[168].add(int(g in ("A","B")))
            for h in HOURS:
                lo, hi = c[f"Q{h}下界 %"], c[f"Q{h}上界 %"]
                if lo is not None and hi is not None and not (0 <= lo <= hi <= 100):
                    continue
                if lo is not None and 80 <= lo <= 100:
                    evidence[h].add(1)
                if hi is not None and 0 <= hi < 80:
                    evidence[h].add(0)
        target = next(iter(grades)) if len(grades) == 1 else ""
        endpoints = {h:next(iter(ev)) for h, ev in evidence.items() if len(ev) == 1}
        conflict = any(len(ev)>1 for ev in evidence.values())
        if target:
            status = "完整档位"
        elif len(grades)>1:
            status = "多条已判曲线跨档"
        elif not endpoints or endpoints.get(24)==1 and endpoints.get(168)==0:
            status = "无可用阈值证据"
        else:
            status = "仅部分阈值"
        audit.append([rid,f["paper"],status,len(curves)," / ".join(sorted(grades)),int(conflict),
                      endpoints.get(24),endpoints.get(168)," | ".join(c["释放曲线ID"] for c in curves)])
        if status not in ("完整档位","仅部分阈值"):
            continue
        rows.append(dict(**f, grade=target, endpoints=endpoints, conflict=conflict, prev=rid in previous,
                         curve_count=len(curves), sources=" | ".join(src), source_url=curves[0]["来源链接"]))
    assert previous <= {r["id"] for r in rows if r["grade"]}
    return rows, audit, ep



def fit_xgb(train, test, labels, params, balanced=False):
    vec = DictVectorizer(sparse=False, dtype=np.float32)
    features = vec.fit_transform([r["X"] for r in train])
    y = np.asarray(labels)
    k = len(np.unique(y))
    assert k == (3 if params["objective"] == "multi:softprob" else 2)
    weights = len(y)/(k*np.bincount(y)[y]) if balanced else None
    dtrain = xgb.DMatrix(features,label=y,weight=weights,nthread=1)
    dtest = xgb.DMatrix(vec.transform([r["X"] for r in test]),nthread=1)
    return xgb.train(params,dtrain,num_boost_round=160).predict(dtest)


def ordinal(train, test, params):
    # 两个时间点分别只接受相应的确定标签。两个模型的词表也分别在训练折拟合。
    probs = []
    for h in HOURS:
        rows = [r for r in train if h in r["endpoints"]]
        probs.append(fit_xgb(rows,test,[r["endpoints"][h] for r in rows],params))
    early, late = probs
    mean = (early+late)/2
    p24, p168 = np.where(early<=late,early,mean), np.where(early<=late,late,mean)
    return np.stack([p24,p168-p24,1-p168],axis=1)


def evaluate(rows,root):
    # 模型与参数按既有 XGBoost 对照固定，各方法在完全相同的留出处方上比较。
    cfg = load("release_xgb_params",root/"XGBoost对照/XGBoost论文留出评估.py").PARAMS
    multi = dict(cfg,num_class=3)
    binary = dict(cfg,objective="binary:logistic",eval_metric="logloss")
    complete = [r for r in rows if r["grade"]]
    assert all(len(r["endpoints"])==2 and not r["conflict"] for r in complete)
    result, fold_rows = [], []
    for paper in sorted({r["paper"] for r in complete}):
        held = [r for r in rows if r["paper"]==paper]
        test = [r for r in held if r["grade"]]
        blocked = {r["fingerprint"] for r in held}
        train = [r for r in rows if r["paper"]!=paper and r["fingerprint"] not in blocked]
        tr = [r for r in train if r["grade"]]
        partial = [r for r in train if not r["grade"]]
        assert {r["paper"] for r in train}.isdisjoint({paper})
        assert {r["fingerprint"] for r in train}.isdisjoint(blocked)
        y = np.array([CLASSES.index(r["grade"]) for r in tr])
        direct = fit_xgb(tr,test,y,multi)
        weighted = fit_xgb(tr,test,y,multi,balanced=True)
        vec = DictVectorizer(sparse=False)
        rf = RandomForestClassifier(n_estimators=160,min_samples_leaf=3,max_features=0.7,
                                    random_state=SEED,n_jobs=1).fit(vec.fit_transform([r["X"] for r in tr]),y)
        mode = np.bincount(y,minlength=3).argmax()
        base = np.tile(np.eye(3)[mode],(len(test),1))
        forecasts = [base,direct,weighted,rf.predict_proba(vec.transform([r["X"] for r in test])),
                     ordinal(tr,test,binary),ordinal(train,test,binary)]
        for pr in forecasts:
            assert pr.shape==(len(test),3) and np.all(pr>=0) and np.allclose(pr.sum(axis=1),1.0,atol=2e-6)
        for i,r in enumerate(test):
            predictions = [CLASSES[int(np.argmax(pr[i]))] for pr in forecasts]
            result.append((r,predictions,[float(x) for x in direct[i]]))
        fold_rows.append([paper,len(test),len(tr),len({r["paper"] for r in tr}),
                          sum(24 in r["endpoints"] for r in partial),sum(168 in r["endpoints"] for r in partial),
                          sum(r["paper"]!=paper and r["fingerprint"] in blocked for r in rows),
                          *[sum(CLASSES[int(v.argmax())]==r["grade"] for v,r in zip(pr,test)) for pr in forecasts]])
    assert len(result)==len(complete)==len({r["id"] for r,_,_ in result})
    return result,fold_rows


def stats(result):
    # 以论文整簇成对重抽样，保留同篇样本与方法之间的相关性。
    papers = sorted({r["paper"] for r,_,_ in result})
    mats = np.zeros((len(papers),len(METHODS),3,3),dtype=int)
    for r, pred, _ in result:
        for j,g in enumerate(pred):
            mats[papers.index(r["paper"]),j,CLASSES.index(r["grade"]),CLASSES.index(g)] += 1
    total = mats.sum(axis=0)
    rng = np.random.default_rng(SEED)
    freq = rng.multinomial(len(papers), np.full(len(papers),1/len(papers)),size=10000)
    boot = (freq@mats.reshape(len(papers),-1)).reshape(-1,len(METHODS),3,3)
    support = boot.sum(axis=-1)
    valid = (support>0).all(axis=(1,2))
    hit = boot.diagonal(axis1=2,axis2=3)
    boot_acc = hit.sum(axis=2)/support.sum(axis=2)
    boot_bal = (hit[valid]/support[valid]).mean(axis=2)
    def ci(a):
        return [float(x) for x in np.quantile(a,[.025,.975])]
    metrics, matrix, thresholds = [], [], []
    for j, method in enumerate(METHODS):
        cm = total[j]
        n = int(cm.sum())
        recall = cm.diagonal()/cm.sum(axis=1)
        metrics.append([method,n,len(papers),int(cm.trace()),float(cm.trace()/n),*ci(boot_acc[:,j]),
                        float(recall.mean()),*ci(boot_bal[:,j]),*[float(v) for v in recall],
                        float((2*cm.diagonal()/(cm.sum(axis=0)+cm.sum(axis=1))).mean()),
                        float(np.mean(mats[:,j].trace(axis1=1,axis2=2)/mats[:,j].sum(axis=(1,2)))),
                        float(recall.mean()-(total[0].diagonal()/total[0].sum(axis=1)).mean()),
                        *ci(boot_bal[:,j]-boot_bal[:,0]),*ci(boot_bal[:,j]-boot_bal[:,1])])
        for k,g in enumerate(CLASSES):
            matrix.append([method,g,*[int(v) for v in cm[k]],int(cm[k].sum()),float(recall[k])])
        for title, positive in [("24 h 内达 80%",[0]),("7 天内达 80%",[0,1])]:
            negative = [k for k in range(3) if k not in positive]
            tp = int(cm[np.ix_(positive,positive)].sum())
            tn = int(cm[np.ix_(negative,negative)].sum())
            pos = int(cm[positive,:].sum())
            neg = n-pos
            thresholds.append([method,title,n,pos,neg,tp,tn,tp/pos,tn/neg,(tp+tn)/n])
    return metrics,matrix,thresholds


def main(root, project):
    rows, audit, ep = get_data(root,project)
    result, folds = evaluate(rows,root)
    metrics, matrix, thresholds = stats(result)
    by_state = []
    for state in sorted({r["registry_state"] for r, _, _ in result}):
        subset = [(r,pred) for r,pred,_ in result if r["registry_state"]==state]
        for j, method in enumerate(METHODS):
            cm = confusion_matrix([r["grade"] for r,_ in subset], [pred[j] for _,pred in subset], labels=list(CLASSES))
            support = cm.sum(axis=1)
            by_state.append([state,method,len(subset),len({r["paper"] for r,_ in subset}),int(cm.trace()),
                             float(cm.trace()/len(subset)),*[int(x) for x in support],*[int(x) for x in cm.diagonal()]])
    predictions = [[r["id"],r["paper"],r["label"],r["registry_state"],r["load"],int(r["prev"]),r["grade"],
                    *pred,*scores,r["curve_count"],r["sources"],r["source_url"]] for r,pred,scores in result]
    path = root/"凝胶释放量验证/液晶凝胶_24小时与7天释放量验证.xlsx"
    numeric = [[r[k] for k in ("终点 h","模型","处方数","论文数","MAE 百分点","MAE 95%下界","MAE 95%上界","RMSE 百分点","R²")]
               for r in ep.sheet(path,"模型表现") if r["模型"] in ("保序双终点 XGB","中位数基线","XGBoost")]
    methods = [
        ["研究目标","已知完整处方组成、载体配比和载药量，预测凝胶或前体的体外释放。主终点是 A/B/C，主比较为直接 XGBoost 对训练折多数档，主指标为 A/B/C 召回率的算术平均。"],
        ["分档依据","A 表示累计释放在 24 小时内达到 80%；B 表示 24 小时时未达到，至 7 天达到；C 表示至 7 天仍未达到。使用已核对的文献曲线平均释放，不以观察提前终止代填 C。"],
        ["入组","使用原图复核宽表、释放明细及既有完整质量配比审核。仅取登记为液晶研究的正载药凝胶或前体，按原有条件排除对照、离体及体内实验。无须有相型信息。处方 ID 只评一次，已合并的曲线别名不再计数。"],
        ["部分阈值","对于无确定 ABC 的处方，仅取有证据的单侧界限。下界至少 80% 可确认为达到，上界严格低于 80% 可确认为未达到。一个时间点在不同曲线有分歧时不使用该点。已判曲线跨档的处方不参加训练或测试。"],
        ["输入","组分和药物身份、各辅料占载体的比例、辅料类别比例、各药物及总载药量。每折在训练处方拟合特征词表；论文 ID、处方名、相型、流变和释放实验条件均不作为特征。"],
        ["论文留出","DOI 归一化，缺 DOI 时用研究 ID。整篇留一，同时排除训练论文内与留出论文已入组处方配比指纹完全一致的记录。该限制也适用于部分标签训练。所有路线共享同一完整档位测试集。"],
        ["比较方法","XGBoost 沿用 160 轮、深度 3、学习率 0.05 等已固定参数。类别平衡版本按该训练折的逆类别频率给权重。随机森林 160 棵树、最小叶节点 3。无测试折调参，备选模型比较属探索性。"],
        ["两道阈值","分别拟合 24 小时、7 天达到 80% 的概率 p24、p168。若 p24 大于 p168，两者取均值。三档概率依次为 p24、p168 − p24、1 − p168，取概率最高的一档。一条路线仅用完整档位，另一条加用训练折的部分标签。"],
        ["不确定性","按论文整簇成对、有放回重抽 10000 次。三档平均召回率的区间基于三档均出现的重抽样。区间反映本批文献之间的差异。各论文等权准确率为逐篇准确率的算术平均。"],
        ["定量释放","连续终点为此前以完整处方为输入的逐篇留出结果，沿用原评估的各时间点合格读数，不要求处方有 A/B/C。此处转录为独立参照，两类测试样本可能重叠。"],
        ["资料定位","逐处方预测含原文链接及判档曲线 ID，可在处方对齐表的释放明细中定位图表及判档依据。N 至 P 列为直接 XGBoost 的 A、B、C 类评分，未经概率校准。"]]
    def tab(name, table, head, data):
        return dict(name=name,table=table,rows=[head,*data])
    return [
        tab("释放分类表现","Performance",["模型","处方数","论文数","判对处方数","总体准确率","准确率下限","准确率上限","三档平均召回","平均召回下限","平均召回上限","A 召回","B 召回","C 召回","宏平均 F1","论文等权准确率","较多数档平均召回差","较多数档差下限","较多数档差上限","较直接模型差下限","较直接模型差上限"],metrics),
        tab("各档混淆","Confusion",["模型","真实档位","预测 A","预测 B","预测 C","该档处方","该档召回率"],matrix),
        tab("逐处方预测","Predictions",["处方ID","留出论文","处方名","状态","载药量 wt%","原联合队列","真实档位",*METHODS,"直接模型 A 评分","直接模型 B 评分","直接模型 C 评分","合格曲线数","支持档位的曲线","原文链接"],predictions),
        tab("到时达标","Thresholds",["模型","终点","处方数","实测达标数","实测未达标数","正确识别达标","正确识别未达标","达标召回率","未达标召回率","总体准确率"],thresholds),
        tab("定量释放参照","Numeric",["终点 h","原评估模型","处方数","论文数","MAE 百分点","MAE 下限","MAE 上限","RMSE 百分点","R²"],numeric),
        tab("各折核查","Folds",["留出论文","测试处方数","完整档训练处方","完整档训练论文","额外 24 h 标签","额外 168 h 标签","跨论文同配比剔除",*METHODS],folds),
        tab("释放标签审计","Audit",["处方ID","论文分组键","处置","合格曲线数","已知档位集合","有阈值冲突","24 h 是否达标","168 h 是否达标","全部合格曲线"],audit),
        tab("凝胶和前体","States",["状态","模型","处方数","论文数","预测正确","准确率","真实 A 数","真实 B 数","真实 C 数","A 判对","B 判对","C 判对"],by_state),
        tab("方法与口径","Methods",["项目","说明"],methods)]


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    for k in ("results","data-root","out"):
        p.add_argument("--"+k,type=Path,required=True)
    args=p.parse_args()
    tables=main(args.results,args.data_root)
    with args.out.open("x",encoding="utf-8") as f:
        json.dump(tables,f,ensure_ascii=False,allow_nan=False)
    for t in tables[0]["rows"][1:]:
        print(t[0],t[3:15],flush=True)

