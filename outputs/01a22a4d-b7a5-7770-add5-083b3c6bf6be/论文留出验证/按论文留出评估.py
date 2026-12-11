"""用已对齐的处方和归一化组分长表复现论文外预测。依赖 numpy、scikit-learn。"""
import argparse
import csv
import hashlib
import json
import re
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np
from sklearn.ensemble import RandomForestClassifier
from sklearn.feature_extraction import DictVectorizer
from sklearn.metrics import accuracy_score, confusion_matrix, f1_score, recall_score
from joblib import Parallel, delayed

SEED = 20261130
TASKS = ('release', 'phase', 'family')
# 分类口径提前固定。精细类别保留明确共存的相组合。
FAMILIES = {
    **dict.fromkeys(['Pn3m','Im3m','Ia3d','Fd3m','Pm3n','P4332','V2','Q2'],'立方相'),
    'H1':'六方相','H2':'六方相','Lalpha':'层状相','Lbeta':'层状相','Lc':'层状相',
    'L2':'L2','sponge':'海绵相','crystalline':'晶态固体'}
FINE = {k.lower():k for k in FAMILIES if k not in ('V2','Q2')}
FINE['lalpha (vesicles)'] = 'Lalpha'
FAMILY_ONLY = {'cubic':'立方相','cubic (space group unresolved)':'立方相','micellar cubic':'立方相',
               'v2':'立方相','q2':'立方相','hexagonal':'六方相','hexagonal (plm)':'六方相',
               'lamellar (coagel)':'层状相'}
OPTICAL = {'isotropic (plm)','isotropic','birefringent (plm)','anisotropic lcp'}
SAFE_INPUTS = {'component','drug'}
def read_csv(path):
    with open(path,encoding='utf-8-sig',newline='') as f:
        return list(csv.DictReader(f))

def normal(s):
    return ' '.join(unicodedata.normalize('NFKC',s).lower().strip().split())

def ingredient(s):
    s=normal(s).removeprefix('other:').replace('_',' ').strip()
    aliases={'fitc-dextran 4 (fd-4)':'fd-4','fluorescein isothiocyanate–dextran (fd-4)':'fd-4',
             '双氯芬酸钠':'diclofenac sodium','c17mge':'c17mge','hydroxycamptothecine (hcpt)':'hydroxycamptothecin'}
    return aliases.get(s,s)

def phase_targets(raw):
    fine, broad = set(),set()
    unresolved_fine = False
    unresolved_broad = False
    for obs in filter(None,raw.split(' | ')):
        terms=[normal(t) for t in obs.split('+')]
        if all(t in OPTICAL for t in terms):
            continue
        exact=set(); family=set()
        for term in terms:
            if term=='water':
                continue
            if term in FINE:
                name=FINE[term];exact.add(name);family.add(FAMILIES[name])
            elif term in FAMILY_ONLY:
                family.add(FAMILY_ONLY[term])
            else:
                # 未分型的共存成分、未识别类型不强行归入最常见相。
                unresolved_fine=unresolved_broad=True
                break
        else:
            if family:
                broad.add('+'.join(sorted(family)))
            if exact and all(t in FINE or t=='water' for t in terms):
                fine.add('+'.join(sorted(exact)))
            elif exact:
                unresolved_fine=True
    family=next(iter(broad)) if len(broad)==1 and not unresolved_broad else ''
    target=next(iter(fine)) if family and len(fine)==1 and not unresolved_fine else ''
    return target,family

def make_recipe(parts):
    weights=defaultdict(float); classes=defaultdict(float)
    if not parts or any(x['complete']!='True' for x in parts):
        return None
    for x in parts:
        if x['kind'] not in SAFE_INPUTS or not x['canonical'] or not x['wt_pct']:
            return None
        v=float(x['wt_pct'])
        if not np.isfinite(v) or not 0<=v<=100:return None
        if v==0:continue
        n=ingredient(x['canonical'])
        if not n or n in ('unknown','unspecified'):return None
        weights[(x['kind'],n)]+=v
        if x['kind']=='component':classes[x['class']]+=v
    if abs(sum(weights.values())-100)>0.500001:return None
    return weights,classes

def signature(weights):
    return tuple(sorted((k,n,round(v,2)) for (k,n),v in weights.items() if v>0))

def features(weights,classes):
    f={};load=0
    for (kind,n),v in weights.items():
        f[kind+' wt% '+n]=round(v,6)
        f[kind+' present '+n]=1.0
        if kind=='drug':load+=v
    for k,v in classes.items():f['excipient class wt% '+k]=round(v,6)
    f['total drug wt%']=round(load,6)
    return f

def parse(args):
    wide=read_csv(args.wide)
    eligible_sids={x['研究ID'] for x in wide}
    comp=defaultdict(list)
    for x in read_csv(args.components):
        if x['study_id'] in eligible_sids:comp[x['study_id'],x['label']].append(x)
    owners=defaultdict(set)
    for x in wide:
        for label in [x['同文处方标签'],*x['原始处方别名'].split(' | ')]:
            if label:owners[x['研究ID'],label].add(x['处方ID'])
    valid=[];audit=[]
    for x in wide:
        sid=x['研究ID'];label=x['同文处方标签'];fid=x['处方ID']
        # 只接收处方本身和已对齐、且只指向一行的别名，不由标签名称推测含量。
        aliases=[a for a in x['原始处方别名'].split(' | ') if a and len(owners[sid,a])==1]
        labels=list(dict.fromkeys([label,*aliases]))
        options=[(a,z) for a in labels if (z:=make_recipe(comp.get((sid,a))))]
        key=(x['DOI'].strip().lower() or sid)
        base={'id':fid,'sid':sid,'paper':key,'label':label,'reported_release':x['ABC档位集合'],
              'reported_phase':x['相态原报告'],'had_phase':int(x['可辨相型'])}
        phase,family=phase_targets(x['相态原报告']) if base['had_phase'] else ('','')
        reason=''
        if not options:reason='缺完整质量组成、可唯一归属的组分明细或质量闭合'
        elif len({signature(z[0]) for _,z in options})>1:reason='同一处方别名有多个不同的完整配比'
        if not reason:
            src,(weights,classes)=options[0]
            f=features(weights,classes)
            load=f['total drug wt%']
            if load==0 and (x['检测药物或示踪物'].strip() or x['表征材料载药状态']=='载药' or x['已有ABC']=='1'):
                reason='有载药或释放记录但完整配比未给出正的载药量'
            if load>0 and x['表征材料载药状态']=='空白' and not x['有释放实测']=='1':
                reason='空白表征与载药配比冲突'
        release=x['ABC档位集合'] if x['ABC档位集合'] in ('A','B','C') else ''
        if not reason and (release or phase or family):
            sig=signature(weights)
            valid.append(dict(base,recipe_label=src,load=load,release=release,phase=phase,family=family,
                            fingerprint=hashlib.sha256(repr(sig).encode()).hexdigest(),X=f))
        status='；'.join(filter(None,[reason,'同处方跨释放档' if ' | ' in x['ABC档位集合'] else '',
                                '无唯一精细相型' if base['had_phase'] and not phase else '']))
        audit.append(dict(base,reason=status,inputs_ok=int(not reason),release_ok=int(not reason and bool(release)),
                          phase_ok=int(not reason and bool(phase)),family_ok=int(not reason and bool(family))))
    assert len({x['id'] for x in valid})==len(valid)
    return valid,audit

def mode(labels):
    c=Counter(labels)
    return sorted(c,key=lambda z:(-c[z],z))[0]

def fold(held,rows):
    test=[x for x in rows if x['paper']==held]
    barred={x['fingerprint'] for x in test}
    others=[x for x in rows if x['paper']!=held]
    train=[x for x in others if x['fingerprint'] not in barred]
    assert not {x['paper'] for x in train}&{held}
    assert not {x['fingerprint'] for x in train}&barred
    out={x['id']:{} for x in test};log=[]
    for task in TASKS:
        tr=[x for x in train if x[task]];te=[x for x in test if x[task]]
        if not te:continue
        vec=DictVectorizer(sparse=False)
        a=vec.fit_transform([x['X'] for x in tr]);b=vec.transform([x['X'] for x in te])
        y=[x[task] for x in tr]
        clf=RandomForestClassifier(n_estimators=160,min_samples_leaf=3,max_features=0.7,
                                   random_state=SEED,n_jobs=1)
        clf.fit(a,y)
        prob=clf.predict_proba(b)
        base=mode(y)
        for q,pr in zip(te,prob):
            pred=str(clf.classes_[np.argmax(pr)])
            out[q['id']][task]={'pred':pred,'base':base,'new_label':q[task] not in clf.classes_}
            if task=='release':out[q['id']][task]['votes']={str(k):round(float(v),6) for k,v in zip(clf.classes_,pr)}
        log.append([held,task,len(tr),len(set(x['paper'] for x in tr)),len(te),
                    sum(bool(x[task]) and x['fingerprint'] in barred for x in others)])
    for task in ('phase','family'):
        y=[(x['release'],x[task]) for x in train if x['release'] and x[task]]
        if not y:continue
        base=mode(y)
        for x in test:
            if x['release'] and x[task]:
                out[x['id']][task]['pairbase']=list(base)
    return out,log

def evaluate(rows):
    papers=sorted({x['paper'] for x in rows})
    folds=Parallel(n_jobs=4)(delayed(fold)(p,rows) for p in papers)
    preds={};logs=[]
    for part,log in folds:
        assert not (preds.keys()&part.keys());preds.update(part);logs.extend(log)
    for x in rows:
        pred=preds[x['id']]
        assert all(bool(x[t])==(t in pred) for t in TASKS)
        x['predictions']=pred
    return logs

def metrics(rows,task,dual=False):
    subset=[x for x in rows if x[task] and (not dual or x['release'])]
    true=[];pred=[];base=[];groups=[]
    for x in subset:
        p=x['predictions']
        if dual:
            true.append(x['release']+' / '+x[task]);pred.append(p['release']['pred']+' / '+p[task]['pred'])
            base.append(' / '.join(p[task]['pairbase']))
        else:
            true.append(x[task]);pred.append(p[task]['pred']);base.append(p[task]['base'])
        groups.append(x['paper'])
    labels=sorted(set(true));correct=np.array(true)==pred;naive=np.array(true)==base
    # 以论文为簇抽样。在每次重抽样中整篇连同所有处方一起计入分子、分母。
    papers=sorted(set(groups));by=np.asarray([[sum(g==k and c for g,c in zip(groups,correct)),sum(g==k and c for g,c in zip(groups,naive)),groups.count(k)] for k in papers])
    rng=np.random.default_rng(SEED)
    drawn=by[rng.integers(len(by),size=(5000,len(by)))].sum(axis=1)
    bounds=lambda a:[float(v) for v in np.percentile(a,[2.5,97.5])]
    result={'n':len(subset),'papers':len(papers),'hits':int(sum(correct)),'acc':float(np.mean(correct)),
            'base_hits':int(sum(naive)),'base':float(np.mean(naive)),'ci':bounds(drawn[:,0]/drawn[:,2]),
            'gain_ci':bounds((drawn[:,0]-drawn[:,1])/drawn[:,2]),'paper_mean':float(np.mean(by[:,0]/by[:,2]))}
    if not dual:
        result['labels']=labels;result['matrix']=confusion_matrix(true,pred,labels=labels).tolist()
        result['macro_f1']=f1_score(true,pred,labels=labels,average='macro',zero_division=0)
        result['balanced_accuracy']=recall_score(true,pred,labels=labels,average='macro',zero_division=0)
        result['unseen']=sum(x['predictions'][task]['new_label'] for x in subset)
    else:
        result['release_hits']=sum(x['predictions']['release']['pred']==x['release'] for x in subset)
        result['phase_hits']=sum(x['predictions'][task]['pred']==x[task] for x in subset)
    return result

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for a in ('wide','components','out'):parser.add_argument('--'+a,type=Path,required=True)
    args=parser.parse_args()
    rows,audit=parse(args);logs=evaluate(rows)
    stats={t:metrics(rows,t) for t in TASKS}
    for t in ('phase','family'):stats['joint_'+t]=metrics(rows,t,True)
    result={'metrics':stats,'rows':rows,'audit':audit,'folds':logs}
    with args.out.open('x',encoding='utf-8') as f:json.dump(result,f,ensure_ascii=False,allow_nan=False)
    print(json.dumps({k:{i:j for i,j in v.items() if i not in ('matrix','labels')} for k,v in stats.items()},ensure_ascii=False,indent=2))
if __name__=='__main__':
    main()

