"""复用既有处方入组与特征规则，以逐篇留出预测对比 XGBoost 和随机森林。

依赖 xgboost==3.1.3、scikit-learn、numpy、openpyxl、joblib。
命令参数可通过 --help 查看。--out 指向一个新的 JSON 文件。
"""
import argparse
import importlib.util
import json
from collections import Counter
from pathlib import Path

import numpy as np
import openpyxl
import xgboost as xgb
from joblib import Parallel, delayed
from sklearn.feature_extraction import DictVectorizer
from sklearn.metrics import confusion_matrix, f1_score, recall_score

SEED = 20261130
ROUNDS = 160
PARAMS = {
    'objective': 'multi:softprob', 'eval_metric': 'mlogloss', 'tree_method': 'hist',
    'max_depth': 3, 'eta': 0.05, 'min_child_weight': 3,
    'subsample': 0.9, 'colsample_bytree': 0.85, 'lambda': 1.0,
    'seed': SEED, 'nthread': 1
}
TASKS = {'release': '释放 A/B/C', 'phase': '精细相型', 'family': '相态大类'}
COLUMNS = {
    'release': ('真实释放', '预测释放', '释放基线'),
    'phase': ('真实精细相型', '预测精细相型', '精细相型基线'),
    'family': ('真实相态大类', '预测相态大类', '相态大类基线')
}
JOINT_BASE = {'joint_phase':'严格双标签基线命中','joint_family':'大类双标签基线命中'}


def load_reference(script):
    spec = importlib.util.spec_from_file_location('formula_reference', script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def sheet_rows(wb, name):
    rows = iter(wb[name].values)
    head = next(rows)
    return [dict(zip(head, row)) for row in rows]


def run_fold(paper, rows):
    test = [r for r in rows if r['paper'] == paper]
    barred = {r['fingerprint'] for r in test}
    others = [r for r in rows if r['paper'] != paper]
    train = [r for r in others if r['fingerprint'] not in barred]
    assert all(r['paper'] != paper and r['fingerprint'] not in barred for r in train)
    result = {r['id']: {} for r in test}
    log = []
    for key, task_name in TASKS.items():
        tr = [r for r in train if r[key]]
        te = [r for r in test if r[key]]
        if not te:
            continue
        vocab = DictVectorizer(sparse=False, dtype=np.float32)
        features = vocab.fit_transform([r['X'] for r in tr])
        test_features = vocab.transform([r['X'] for r in te])
        names, y = np.unique([r[key] for r in tr], return_inverse=True)
        assert len(names) >= 2
        dtrain = xgb.DMatrix(features, label=y, nthread=1)
        dtest = xgb.DMatrix(test_features, nthread=1)
        model = xgb.train(dict(PARAMS, num_class=len(names)), dtrain, num_boost_round=ROUNDS)
        probabilities = model.predict(dtest)
        assert np.allclose(probabilities.sum(axis=1), 1.0, atol=2e-6)
        base = names[np.argmax(np.bincount(y))]
        for r, scores in zip(te, probabilities):
            entry = {'xgb':str(names[np.argmax(scores)]), 'base':str(base),
                     'unseen':r[key] not in names}
            if key == 'release':
                entry['scores'] = {str(n):float(v) for n,v in zip(names,scores)}
            result[r['id']][key] = entry
        removed = sum(bool(r[key]) and r['fingerprint'] in barred for r in others)
        log.append([paper, task_name, len(tr), len({r['paper'] for r in tr}), len(te), removed])
    return result, log


def paired_stats(part):
    # 每条记录内的两个模型共用同一真实标签，重抽样时整篇论文一起进入。
    papers = sorted({r['paper'] for r in part})
    counts = np.array([[sum(r['xok'] for r in part if r['paper']==p),
                        sum(r['rok'] for r in part if r['paper']==p),
                        sum(r['paper']==p for r in part)] for p in papers])
    rng = np.random.default_rng(SEED)
    sims = counts[rng.integers(len(papers),size=(5000,len(papers)))].sum(axis=1)
    ci = lambda v: np.percentile(v, [2.5,97.5]).tolist()
    n = len(part)
    hits, rf_hits = (int(v) for v in counts[:,:2].sum(axis=0))
    return {'n':n,'papers':len(papers),'hits':hits,'rf_hits':rf_hits,
            'base_hits':sum(r['bok'] for r in part),
            'acc':hits/n,'rf_acc':rf_hits/n,'delta':(hits-rf_hits)/n,
            'ci':ci(sims[:,0]/sims[:,2]),'delta_ci':ci((sims[:,0]-sims[:,1])/sims[:,2]),
            'xonly':sum(r['xok'] and not r['rok'] for r in part),
            'rfonly':sum(r['rok'] and not r['xok'] for r in part),
            'both':sum(r['xok'] and r['rok'] for r in part),
            'paper_mean':float(np.mean(counts[:,0]/counts[:,2]))}


def compare(rows, pred, reference):
    results = []
    for row in rows:
        rid = row['id']
        old = reference[rid]
        assert old['论文分组键'] == row['paper'] and old['配比指纹'] == row['fingerprint'][:16]
        for task, (truth_col, rf_col, base_col) in COLUMNS.items():
            truth = row[task]
            assert (old[truth_col] or '') == truth
            if not truth:
                continue
            item = pred[rid][task]
            assert old[base_col] == item['base']
            results.append(dict(id=rid, sid=row['sid'], paper=row['paper'], label=row['label'],
                                task=task,truth=truth,xgb=item['xgb'],rf=old[rf_col],
                                xok=int(truth==item['xgb']),rok=int(truth==old[rf_col]),
                                bok=int(truth==item['base']),unseen=item['unseen'],
                                scores=item.get('scores',{})))
        for phase_task in ('phase','family'):
            if not (row['release'] and row[phase_task]):
                continue
            key = 'joint_'+phase_task
            truth = row['release']+' / '+row[phase_task]
            xx = pred[rid]['release']['xgb']+' / '+pred[rid][phase_task]['xgb']
            rr = old[COLUMNS['release'][1]]+' / '+old[COLUMNS[phase_task][1]]
            results.append(dict(id=rid, sid=row['sid'], paper=row['paper'], label=row['label'],
                                task=key, truth=truth, xgb=xx, rf=rr, xok=int(xx==truth),
                                rok=int(rr==truth), bok=int(old[JOINT_BASE[key]])))
    assert len({(r['id'],r['task']) for r in results}) == len(results)
    stats = {}
    for task in ['release','phase','joint_phase','family','joint_family']:
        part = [r for r in results if r['task']==task]
        s = paired_stats(part)
        if task in TASKS:
            truth = [r['truth'] for r in part]
            names = sorted(set(truth))
            s['labels'] = names
            for algo in ('xgb','rf'):
                guess = [r[algo] for r in part]
                s[algo+'_cm'] = confusion_matrix(truth,guess,labels=names).tolist()
                s[algo+'_f1'] = float(f1_score(truth,guess,labels=names,average='macro',zero_division=0))
                s[algo+'_bal'] = float(recall_score(truth,guess,labels=names,average='macro',zero_division=0))
        stats[task] = s
    return results, stats


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for opt in ('wide','components','reference-script','reference-workbook','out'):
        p.add_argument('--'+opt,type=Path,required=True)
    args = p.parse_args()
    rows,_ = load_reference(args.reference_script).parse(args)
    wb = openpyxl.load_workbook(args.reference_workbook,read_only=True,data_only=True)
    original = {x['处方ID']:x for x in sheet_rows(wb,'逐处方预测')}
    assert len(rows) == len(original) and {r['id'] for r in rows}==set(original)
    studies = sorted({r['paper'] for r in rows})
    # 整篇论文独立训练；每个模型内部只用一个线程。
    splits = Parallel(n_jobs=4,prefer='threads')(delayed(run_fold)(p,rows) for p in studies)
    details, logs = {}, []
    for predictions,log in splits:
        assert not (predictions.keys() & details.keys())
        details.update(predictions)
        logs.extend(log)
    fold_ref = [list(r.values()) for r in sheet_rows(wb,'分折核查')]
    assert sorted(logs)==sorted(fold_ref)
    results, stats = compare(rows,details,original)
    assert sorted((v['n'],v['rf_hits']) for v in stats.values()) == sorted(
        (r['处方数'],r['命中数']) for r in sheet_rows(wb,'验证汇总'))
    wb.close()
    bundle = {'version':xgb.__version__, 'rounds':ROUNDS, 'params':PARAMS,
              'metrics':stats,'rows':results,'folds':logs}
    with args.out.open('x',encoding='utf-8') as f:
        json.dump(bundle,f,ensure_ascii=False,allow_nan=False)
    for task,s in stats.items():
        print(task,s['hits'],s['rf_hits'],s['n'],s['delta_ci'])

if __name__=='__main__':
    main()

