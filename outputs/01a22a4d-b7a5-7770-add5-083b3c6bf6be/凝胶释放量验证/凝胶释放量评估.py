"""凝胶与原位成胶前体的逐论文释放量回归。依赖 numpy、scikit-learn、xgboost、openpyxl、joblib。"""
import argparse
import csv
import hashlib
import importlib.util
import json
import math
import re
import warnings
from collections import Counter, defaultdict
from itertools import combinations
from pathlib import Path

import numpy as np
import openpyxl
import xgboost as xgb
from joblib import Parallel, delayed
from sklearn.ensemble import RandomForestClassifier, RandomForestRegressor
from sklearn.exceptions import ConvergenceWarning
from sklearn.feature_extraction import DictVectorizer
from sklearn.model_selection import GroupKFold
from sklearn.neural_network import MLPRegressor
from threadpoolctl import threadpool_limits

SEED = 20261130
HOURS = (24,168)
METHODS = ('中位数基线','随机森林','XGBoost','双隐藏层神经网络','仅身份 XGB','身份与载体配比 XGB','加预测相态 XGB')
ORDERED = '保序双终点 XGB'
PHASES = ('六方相','立方相','层状相','L2','混相','其他')
ELIGIBLE = {'gel','precursor'}

def sheet(path, tab):
    wb=openpyxl.load_workbook(path, read_only=True, data_only=True)
    rows=iter(wb[tab].values)
    cols=next(rows)
    out=[dict(zip(cols,r)) for r in rows]
    wb.close()
    return out

def parts(args):
    spec=importlib.util.spec_from_file_location('formula_reference',args.reference_script)
    ref=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ref)
    wide=ref.read_csv(args.wide)
    ids={r['研究ID'] for r in wide}
    studies={r['study_id']:r for r in ref.read_csv(args.studies) if r['study_id'] in ids}
    components=defaultdict(list)
    for r in ref.read_csv(args.components):
        if r['study_id'] in ids:
            components[r['study_id'],r['label']].append(r)
    owners=defaultdict(set)
    for r in wide:
        for lab in [r['同文处方标签'],*r['原始处方别名'].split(' | ')]:
            if lab: owners[r['研究ID'],lab].add(r['处方ID'])
    audit={r['处方ID']:r for r in sheet(args.eligibility,'入组审计')}
    raw={r['curve_id']:r for r in ref.read_csv(args.curves) if r['study_id'] in ids}
    recipes={}
    phase_rows=[]
    for row in wide:
        rid,sid,lab=row['处方ID'],row['研究ID'],row['同文处方标签']
        if not audit[rid]['输入合格']:continue
        labels=[lab,*[a for a in row['原始处方别名'].split(' | ') if a and len(owners[sid,a])==1]]
        opts=[(a,z) for a in dict.fromkeys(labels) if (z:=ref.make_recipe(components.get((sid,a))))]
        assert len({ref.signature(z[0]) for a,z in opts})==1
        src,(weights,classes)=opts[0]
        sig=hashlib.sha256(repr(ref.signature(weights)).encode()).hexdigest()
        # 以辅料总量作分母，使第二层配比特征不隐含给药量。
        vehicle=sum(v for (k,n),v in weights.items() if k=='component')
        load=sum(v for (k,n),v in weights.items() if k=='drug')
        X={}
        for (kind,n),v in weights.items():
            X['身份|'+kind+'|'+n]=1.0
            if kind=='component':X['载体配比|'+n]=100*v/vehicle
            else:X['载药量|'+n]=v
        if vehicle:
            for n,v in classes.items():X['载体配比|类别|'+n]=100*v/vehicle
        X['载药量|总计']=load
        state={r['state'] for r in components[sid,src]}
        item=dict(id=rid,sid=sid,paper=row['DOI'].strip().lower() or sid,label=lab,
                  fingerprint=sig, X=X, load=load,drugs=tuple(sorted(n for k,n in weights if k=='drug')),
                  registry_state='/'.join(sorted(state)),is_lc=studies[sid]['is_lc_formulation']=='True')
        recipes[rid]=item
        if row['可辨相型']=='1' and state and state<=ELIGIBLE and item['is_lc']:
            _,family=ref.phase_targets(row['相态原报告'])
            if family:
                fam='混相' if '+' in family else family if family in PHASES else '其他'
                phase_rows.append(dict(item,phase=fam))
    curves=[]; broad=defaultdict(list)
    for row in sheet(args.alignment,'释放明细'):
        rid=row['处方ID']
        if rid not in recipes or not row['计入实测']:continue
        f=recipes[rid];cid=row['释放曲线ID'];r=raw[cid]
        assert cid==row['本表主曲线ID'] and r['study_id']==f['sid']
        y={}
        for h in HOURS:
            v=row[f'Q{h} %']
            if not isinstance(v,(float,int)) or not (0<=v<=100):continue
            low,up=row[f'Q{h}下界 %'],row[f'Q{h}上界 %']
            if (low is not None and v<low-1) or (up is not None and v>up+1):continue
            if r['duration_h'] and float(r['duration_h'])<0.98*h:continue
            y[h]=v
        if not y:continue
        test=row['实验名称'] or ''
        reason=''
        if not f['is_lc'] or r['comp_state'] not in ELIGIBLE:reason='未登记为液晶研究内的凝胶或前体'
        elif r['control_guess']=='True':reason='对照标记'
        elif f['load']<=0:reason='无正载药量'
        elif re.search(r'\bex[ -]?vivo\b|\bin[ -]?vivo\b|permeation through skin',test,re.I):reason='离体或体内实验'
        # 甘油三酯等非液晶油对照、层状囊泡会在部分混合研究中出现。原宽表状态优先。
        q=dict(id=rid,sid=f['sid'],paper=f['paper'],label=f['label'],curve=cid,state=r['comp_state'],
               test=test,condition=row['分组条件'] or '',medium=row['介质'] or '',temp=row['温度 °C'],
               apparatus=r['apparatus'],figure=row['原文图表'] or '',url=row['来源链接'] or '',
               y=y,exclusion=reason)
        broad[rid].append(q)
        if not reason:curves.append(q)
    assert len({r['curve'] for r in curves})==len(curves)
    return recipes,phase_rows,curves,broad

def select_curves(recipes,curves):
    groups=defaultdict(list)
    for c in curves:groups[c['id']].append(c)
    rows=[]
    for rid,records in groups.items():
        obs={}
        for h in HOURS:
            available=sorted((c for c in records if h in c['y']),key=lambda r:r['curve'])
            if not available:continue
            # 文献登记顺序中的第一条合格曲线。选择与实测值及预测误差大小无关。
            c=available[0];vals=[r['y'][h] for r in available]
            obs[h]=dict(y=c['y'][h],curve=c['curve'],test=c['test'],medium=c['medium'],condition=c['condition'],
                        temp=c['temp'],apparatus=c['apparatus'],figure=c['figure'],state=c['state'],n=len(vals),
                        lo=min(vals),hi=max(vals))
        rows.append(dict(recipes[rid],obs=obs))
    return sorted(rows,key=lambda r:r['id'])

def phase_probs(train_phase, targets, banned, target_fps):
    pool=[r for r in train_phase if r['paper'] not in banned and r['fingerprint'] not in target_fps]
    assert pool and all(r['paper'] not in banned and r['fingerprint'] not in target_fps for r in pool)
    vec=DictVectorizer(sparse=False,dtype=np.float32)
    train=vec.fit_transform([r['X'] for r in pool]); test=vec.transform([r['X'] for r in targets])
    model=RandomForestClassifier(n_estimators=72,min_samples_leaf=3,max_features=0.7,random_state=SEED,n_jobs=1)
    model.fit(train,[r['phase'] for r in pool])
    probs=model.predict_proba(test)
    return {r['id']:{'预测相态|'+k:float(p) for k,p in zip(model.classes_,v)} for r,v in zip(targets,probs)}

def crossfit_phase(reference,tr,te,held,barred):
    # 内层以论文为单位产生训练处方的相态预测，外层留出的整篇论文永不进入两级模型。
    outer_pool=[r for r in reference if r['paper']!=held and r['fingerprint'] not in barred]
    ptest=phase_probs(outer_pool,te,{held},barred)
    pred=dict(ptest); groups=np.array([r['paper'] for r in tr])
    for _,v in GroupKFold(5).split(np.arange(len(tr)),groups=groups):
        rows=[tr[i] for i in v]
        preds=phase_probs(outer_pool,rows,{r['paper'] for r in rows},{r['fingerprint'] for r in rows})
        assert not pred.keys()&preds.keys();pred.update(preds)
    return pred

def xgb_predict(a,y,b):
    d=xgb.DMatrix(a,label=y,nthread=1)
    par=dict(objective='reg:squarederror',tree_method='hist',max_depth=3,eta=0.05,min_child_weight=3,
             subsample=0.9,colsample_bytree=0.85,reg_lambda=1.0,seed=SEED,nthread=1)
    mod=xgb.train(par,d,num_boost_round=160)
    return mod.predict(xgb.DMatrix(b,nthread=1))

def network(a,y,b):
    # 将百分数与存在位缩放到有界范围；缩放只看训练折。
    a,b=np.log1p(a),np.log1p(b)
    lo,hi=a.min(axis=0),a.max(axis=0)
    span=np.where(hi>lo,hi-lo,1.0)
    train=(a-lo)/span;test=np.clip((b-lo)/span,0,1)
    mu=y.mean();std=max(y.std(),1.0)
    model=MLPRegressor(hidden_layer_sizes=(32,16),activation='relu',alpha=0.1,
                       solver='adam',learning_rate_init=0.002,batch_size=32,max_iter=200,
                       early_stopping=False,tol=0.0,n_iter_no_change=201,random_state=SEED)
    with warnings.catch_warnings():
        warnings.simplefilter('ignore',ConvergenceWarning)
        model.fit(train,(y-mu)/std)
    return mu+std*model.predict(test)

def fold(held,rows,phase):
    te=[r for r in rows if r['paper']==held];barred={r['fingerprint'] for r in te}
    tr=[r for r in rows if r['paper']!=held and r['fingerprint'] not in barred]
    assert {r['paper'] for r in te}.isdisjoint({r['paper'] for r in tr})
    assert barred.isdisjoint({r['fingerprint'] for r in tr})
    pp=crossfit_phase(phase,tr,te,held,barred)
    preds=[];logs=[];both=defaultdict(dict)
    for h in HOURS:
        train=[r for r in tr if h in r['obs']];test=[r for r in te if h in r['obs']]
        labels=np.array([r['obs'][h]['y'] for r in train],dtype=float)
        vec=DictVectorizer(sparse=False,dtype=np.float32)
        a=vec.fit_transform([r['X'] for r in train])
        forecasts=xgb_predict(a,labels,vec.transform([r['X'] for r in te]))
        for r,v in zip(te,forecasts):
            both[r['id']][h]=float(np.clip(v,0,100))
        if not test:continue
        b=vec.transform([r['X'] for r in test])
        feats=vec.get_feature_names_out()
        assert all(n.startswith(('身份|','载体配比|','载药量|')) for n in feats)
        mask1=np.array([k.startswith('身份|') for k in feats])
        mask2=np.array([not k.startswith('载药量|') for k in feats])
        forest=RandomForestRegressor(n_estimators=160,min_samples_leaf=3,max_features=0.7,random_state=SEED,n_jobs=1)
        forest.fit(a,labels)
        add=lambda group:np.array([[pp[r['id']].get('预测相态|'+k,0.0) for k in PHASES] for r in group],dtype=np.float32)
        out=[np.full(len(test),np.median(labels)),forest.predict(b),[both[r['id']][h] for r in test],network(a,labels,b),
             xgb_predict(a[:,mask1],labels,b[:,mask1]),xgb_predict(a[:,mask2],labels,b[:,mask2]),
             xgb_predict(np.column_stack((a,add(train))),labels,np.column_stack((b,add(test))))]
        for i,r in enumerate(test):
            obs=r['obs'][h]
            preds.append(dict(id=r['id'],paper=held,sid=r['sid'],label=r['label'],drugs='; '.join(r['drugs']),
                              h=h,**obs,pred={k:float(np.clip(out[j][i],0,100)) for j,k in enumerate(METHODS)}))
        removed=sum(r['paper']!=held and r['fingerprint'] in barred and h in r['obs'] for r in rows)
        logs.append([held,h,len(train),len({r['paper'] for r in train}),len(test),removed])
    for r in preds:
        early,late=both[r['id']][24],both[r['id']][168]
        q24,q168=(early,late) if early<=late else ((early+late)/2,)*2
        r.update(raw24=early,raw168=late,ordered24=q24,ordered168=q168)
        r['pred'][ORDERED]=q24 if r['h']==24 else q168
    return preds,logs

def summarize(z):
    y=np.array([r['y'] for r in z]);papers=sorted({r['paper'] for r in z});lookup={p:i for i,p in enumerate(papers)}
    g=np.array([lookup[r['paper']] for r in z]);cnt=np.bincount(g)
    rng=np.random.default_rng(SEED);draws=rng.integers(len(cnt),size=(5000,len(cnt)))
    denom=cnt[draws].sum(axis=1)
    errors={k:np.array([r['pred'][k]-r['y'] for r in z]) for k in (*METHODS,ORDERED)}
    def limits(series):
        sums=np.bincount(g,weights=series)
        return np.percentile(sums[draws].sum(axis=1)/denom,[2.5,97.5]).tolist()
    out=[]
    for k,e in errors.items():
        ae=np.abs(e);base=np.abs(errors[METHODS[0]])-ae
        xgbdiff=np.abs(errors['XGBoost'])-ae
        out.append(dict(method=k,n=len(z),papers=len(cnt),mae=float(ae.mean()),rmse=float(np.sqrt(np.mean(e**2))),
                        r2=float(1-np.sum(e**2)/np.sum((y-np.mean(y))**2)),mae_ci=limits(ae),
                        baseline_gain=float(base.mean()),gain_ci=limits(base),xgb_gain=float(xgbdiff.mean()),
                        xgb_gain_ci=limits(xgbdiff),paper_mae=float(np.mean(np.bincount(g,weights=ae)/cnt))))
    return out

def rankings(z):
    groups=defaultdict(list)
    for r in z:
        if r['medium'] and r['drugs']:
            key=(r['paper'],r['drugs'],r['test'],r['medium'],r['condition'],r['temp'],r['apparatus'])
            groups[key].append(r)
    out=[]
    for key,group in groups.items():
        scores=Counter();n=0
        for a,b in combinations(group,2):
            delta=a['y']-b['y']
            if abs(delta)<5:continue
            n+=1
            for mod in (*METHODS,ORDERED):
                v=(a['pred'][mod]-b['pred'][mod])*delta
                scores[mod]+=1 if v>0 else 0.5 if v==0 else 0
        if n:out.append(dict(paper=key[0],drug=key[1],test=key[2],medium=key[3],n=n,scores=dict(scores)))
    return out

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for opt in ('wide','components','curves','alignment','eligibility','reference-script','studies','out'):
        parser.add_argument('--'+opt,type=Path,required=True)
    a=parser.parse_args()
    recipes,phase,curves,broad=parts(a)
    rows=select_curves(recipes,curves)
    for h in HOURS:
        z=[r for r in rows if h in r['obs']]
        print(h,len(z),len({r['paper'] for r in z}),flush=True)
    with threadpool_limits(limits=1):
        jobs=Parallel(n_jobs=4,backend='loky')(delayed(fold)(p,rows,phase) for p in sorted({r['paper'] for r in rows}))
    preds=[r for x,_ in jobs for r in x];logs=[q for _,log in jobs for q in log]
    assert len({(r['id'],r['h']) for r in preds})==len(preds)==sum(len(r['obs']) for r in rows)
    stats={};rank={};sensitivity={}
    for h in HOURS:
        z=[r for r in preds if r['h']==h]
        stats[h]=summarize(z);rank[h]=rankings(z);sensitivity[h]=summarize([r for r in z if r['n']==1])
    multi=[]
    for rid,rs in broad.items():
        for h in HOURS:
            available=[c for c in rs if h in c['y']]
            if len(available)>1:
                multi.extend(dict(c,h=h,value=c['y'][h],spread=max(a['y'][h] for a in available)-min(a['y'][h] for a in available)) for c in available)
    selected={(r['id'],r['h']):r['curve'] for r in preds}
    audit=[]
    for rs in broad.values():
        for c in rs:
            for h,v in c['y'].items():
                audit.append(dict(id=c['id'],sid=c['sid'],curve=c['curve'],h=h,y=v,state=c['state'],test=c['test'],
                                  medium=c['medium'],temp=c['temp'],condition=c['condition'],figure=c['figure'],source=c['url'],
                                  reason=c['exclusion'] or ('入组' if selected[c['id'],h]==c['curve'] else '同处方其他曲线')))
    pkg=dict(metrics=stats,single=sensitivity,details=preds,folds=logs,ranking=rank,multi=multi,audit=audit,
             phase_n=len(phase),phase_papers=len({r['paper'] for r in phase}))
    with a.out.open('x',encoding='utf-8') as f:json.dump(pkg,f,ensure_ascii=False,allow_nan=False)
    for h,s in stats.items():print(h,[(r['method'],round(r['mae'],2)) for r in s])
if __name__=='__main__':main()

