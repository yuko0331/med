"""标准化液晶凝胶释放实验条件并按论文留出比较。需前次两份评估脚本与其中的输入文件。"""
import argparse
import importlib.util
import json
import re
from collections import Counter, defaultdict
from pathlib import Path
import numpy as np
import xgboost as xgb
from sklearn.feature_extraction import DictVectorizer
from joblib import Parallel, delayed

SEED=20261130
METHODS=('全库处方模型','限条件处方模型','同条件中位数','多曲线仅处方','多曲线处方加条件')
DEV={'membraneless':'无膜','dialysis_bag':'透析袋','USP_paddle':'桨法','USP_basket':'篮法','franz_cell':'Franz扩散池','other':'其他装置','':'未报告'}
GROUP={'D':'磷酸盐系透析袋','M':'磷酸盐系无膜','DS':'明示盐水无添加透析袋','MS':'明示盐水无添加无膜','DA':'兼容pH范围透析袋','MA':'兼容pH范围无膜'}
REVIEW={
'30200615':('同条件跨图参照','方法2.4/体外释放段、图3a、4、5；F2不同载量及与上市品比较，匹配同编号和载量后跨图只取一次。'),
'32521610':('介质与装置同时改变','方法中试验I/II及图3–5；模拟泪液中的直接释放，与Scissor装置碳酸盐接收池的扩散终点分别保留。'),
'34103913':('同方双药的不同测定物','体外释放及图7A/B分别测SN、5-FU。双药制剂两条曲线保留，不能当作同一药物的重复。'),
'34547899':('介质及pH改变','方法及图6A–D；同一块体凝胶分别在PBS、模拟鼻液及空腹模拟胃液中测定，标称pH分别为7.4、6.4、1.6。'),
'7XL4KIIS':('同条件跨图参照','PDF第6页图4A、5；OG体系中的伊立替康盐酸盐为共同参照，时间与平方根时间作图各出现一次。'),
'8UDIPV4Z':('表面活性剂浓度改变','PDF第3页方法2.4、第6页图6；相同篮法和基液，Tween 80的质量体积浓度为0、0.02%、0.2%、2.0%。'),
'IXMN95TU':('制备的灭菌工艺改变','PDF第5页图5；同配比的高压蒸汽、辐照、无菌过滤、未处理对照。作为制备差异保留。'),
'QPI7AV85':('装置、pH及跨图参照','PDF第3页方法及第5页图2A/E/F/H；固定同方后，E比较有膜/无膜，F比较pH，A与H另作系列参照。')}
# 补充数据只来自本研究的文献，不把同文其他实验的pH借给释放实验。
MW={'30200615':14,'6EJFSN76':14,'H9IBF44J':8,'TIHTHX4E':14,'ZWMALSGT':14,'QPI7AV85':3.5,'40838067':12,'NTBJ268B':12,'IXMN95TU':100}
PB_DEFINED={'QPI7AV85','TIHTHX4E','35214184'}
SALINE_CONFIRMED={'7FWM7E9N','GRWTYB6C','LNQB3EUA','42668512','6EJFSN76','H9IBF44J','33638122','34547899'}

def module(path):
    spec=importlib.util.spec_from_file_location('gel_endpoint',path)
    mod=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod

def number(x):
    try:return float(x)
    except (TypeError,ValueError):return None

def normalize(r):
    s=r['medium'].lower();sid=r['study_id'];test=r['test'].lower()
    dev=DEV[r['apparatus']]
    if 'scissor' in test:dev='Scissor接收池'
    if 'rotating dialysis cell' in test:dev='旋转透析池'
    ph=number(r['medium_ph']);lo=hi=ph
    if '7.2–7.4' in s or '7.2-7.4' in s:lo,hi=7.2,7.4
    if 'triethylamine' in s:medium='三乙胺磷酸体系'
    elif 'acetate-phosphate' in s:medium='乙酸盐/磷酸盐混合缓冲'
    elif 'pbs' in s or 'phosphate' in s:
        if sid in PB_DEFINED:medium='PB（盐水未证实）'
        elif 'phosphate-buffered saline' in s or 'saline phosphate buffer' in s or sid in SALINE_CONFIRMED:medium='磷酸盐缓冲盐水'
        elif 'pbs' in s:medium='原文称PBS（盐组成待核）'
        else:medium='磷酸盐缓冲液'
    elif 'tear' in s:medium='模拟泪液'
    elif 'nasal' in s:medium='模拟鼻液'
    elif 'gastric' in s:medium='模拟胃液'
    elif 'carbonate' in s:medium='碳酸盐缓冲液'
    elif 'sbf' in s:medium='模拟体液'
    elif 'saline' in s:medium='生理盐水'
    elif 'ethanol' in s or 'etoh' in s or 'pg in water' in s:medium='水与有机溶剂'
    elif 'water' in s:medium='水'
    else:medium='未报告' if not s else '其他'
    surf=''
    if re.search(r'tween\s*80',s):surf='Tween 80'
    elif 'polysorbate 20' in s:surf='Tween 20'
    elif re.search('dodecyl sulfate|lauryl sulfate',s):surf='SDS'
    elif 'ceteth' in s:surf='PPG-5-CETETH-20'
    pct=None
    if surf:
        tag=r'(?:Tween\s*80|polysorbate\s*20|sodium\s+(?:dodecyl|lauryl)\s+sulfate|PPG-5-CETETH-20)'
        nums=re.search(r'([\d.]+)\s*%\s*(?:(?:\([wmv/]+\)|[wmv/]+)\s*)?'+tag,s,re.I) or re.search(tag+r'\s*\(\s*([\d.]+)\s*%',s,re.I)
        if nums:pct=float(nums[1])
    if sid=='8UDIPV4Z':pct=float(test.split('%')[0])
    basis='w/v' if 'w/v' in s else 'w/w' if 'w/w' in s else '基准未报'
    if 'ethanol' in s or 'etoh' in s:solvent='乙醇'
    elif 'pg in water' in s:solvent='丙二醇'
    else:solvent=''
    preserve='叠氮化钠' if 'azide' in s or 'nan₃' in s else '氯丁醇' if 'chlorobutanol' in s else ''
    clean=bool(s) and (not surf or pct==0) and not solvent
    kind='磷酸盐系' if medium in ('PB（盐水未证实）','磷酸盐缓冲盐水','原文称PBS（盐组成待核）','磷酸盐缓冲液') else medium
    temp=number(r['temp_c']);mw=number(r['mwco_kda'])
    if mw is None and dev=='透析袋':mw=MW.get(sid)
    mwlo,mwhi=(6,8) if sid=='EWRMLJJW' and dev=='透析袋' else (mw,mw)
    m=re.search(r'(\d+(?:\.\d+)?)\s*rpm',r['agitation'],re.I);rpm=float(m[1]) if m else None
    groups=[]
    if kind=='磷酸盐系' and temp==37 and clean and dev in ('透析袋','无膜') and lo is not None:
        pre='D' if dev=='透析袋' else 'M'
        if lo>=7.2 and hi<=7.4:groups.append(pre+'A')
        if lo==hi==7.4:
            groups.append(pre)
            if medium=='磷酸盐缓冲盐水' and not preserve:groups.append(pre+'S')
    cond=r['series_condition']
    storage=('储存' in cond and not ('0个月' in cond or '储存前' in cond))
    changed_process=sid=='IXMN95TU' and r['curve_id'].startswith(sid+'-T04-') and cond!='对照'
    other_analyte=sid=='34103913' and '-T02-' in r['curve_id'] and 'SN+5-FU' in r['label'].replace(' ','').upper()
    return dict(medium=medium,kind=kind,device=dev,temp=temp,lo=lo,hi=hi,surf=surf,pct=pct,basis=basis,
                solvent=solvent,preserve=preserve,mwlo=mwlo,mwhi=mwhi,rpm=rpm,volume=number(r['volume_ml']),groups=groups,
                aged=storage,processed=changed_process,alt=other_analyte)

def protocol_features(p):
    f={'实验|介质|'+p['medium']:1.,'实验|装置|'+p['device']:1.,
       '实验|表活|'+(p['surf'] if p['pct']!=0 else ''):1.,'实验|溶剂|'+p['solvent']:1.,
       '实验|防腐剂|'+p['preserve']:1.}
    if p['pct'] is not None:f['实验|表活浓度%|'+p['basis']]=p['pct']
    for key in ('lo','hi','temp','mwlo','mwhi','rpm','volume'):
        if p[key] is not None:f['实验|'+key]=p[key];f['实验|有记录|'+key]=1.
    return f

def fit(rows,test,include_protocol=False,weighted=False):
    def make(r):
        f=r['X']
        return dict(f,**protocol_features(r['p'])) if include_protocol else f
    dv=DictVectorizer(dtype=np.float32,sparse=False)
    a=dv.fit_transform([make(r) for r in rows]);bt=dv.transform([make(r) for r in test])
    counts=Counter(r['id'] for r in rows)
    d=xgb.DMatrix(a,label=[r['y'] for r in rows],weight=[1/counts[r['id']] for r in rows] if weighted else None,nthread=1)
    model=xgb.train(dict(objective='reg:squarederror',tree_method='hist',max_depth=3,eta=.05,min_child_weight=3,
                         subsample=.9,colsample_bytree=.85,reg_lambda=1.,seed=SEED,nthread=1),d,num_boost_round=160)
    return np.clip(model.predict(xgb.DMatrix(bt,nthread=1)),0,100)

def reference(rows):
    result={}
    for r in sorted(rows,key=lambda r:(r['id'],r['curve'])):result.setdefault(r['id'],r)
    return list(result.values())

def comparison_rows(rows):
    result={}
    for r in sorted(rows,key=lambda r:(r['id'],r['curve'])):
        p=r['p']
        if any(p[x] for x in ('aged','processed','alt')):continue
        # 对8篇复核论文中跨图的共同参照和一致的同方同规试验，每一可区分条件仅保留一次。
        # 缺少介质或装置时不与其他记录自动合并。
        # 图2F明确离子浓度为0.020 M；该文对应主试验的两种写法代表同一基液，具体pH另行比较。
        liquid=r['raw']['medium']
        if r['sid']=='QPI7AV85' and '0.020 M' in liquid:liquid='磷酸盐基液，离子浓度0.020 M'
        signature=(r['id'],r['h'],liquid,p['device'],p['lo'],p['hi'],p['temp'],p['rpm'],
                   p['volume'],p['mwlo'],p['mwhi'],p['solvent'],p['surf'],p['pct'],p['basis'],p['preserve'])
        if not r['raw']['medium'] or p['device']=='未报告':signature+=(r['curve'],)
        result.setdefault(signature,r)
    return list(result.values())

def folded(held,rows,arm_sets):
    banned={r['fp'] for r in rows if r['paper']==held}
    out=[];logs=[]
    for h in (24,168):
        allrows=[r for r in rows if r['h']==h]
        old=reference(allrows)
        clean=comparison_rows(allrows)
        train=lambda rs:[r for r in rs if r['paper']!=held and r['fp'] not in banned]
        tr=train(old);multi=train(clean)
        for arm in arm_sets:
            available=clean if arm=='全条件' else [r for r in clean if arm in r['p']['groups']]
            representatives=reference(available)
            test=[r for r in representatives if r['paper']==held]
            if not test:continue
            subset=train(representatives);npa=len({r['paper'] for r in subset})
            assert all(r['paper']!=held and r['fp'] not in banned for r in tr+multi+subset)
            # 少于三个训练论文时只显示覆盖，避免把单论文实验当作可检验的跨研究比较。
            if npa<3:
                logs.append([arm,h,held,len(test),len(subset),npa,False]);continue
            logs.append([arm,h,held,len(test),len(subset),npa,True])
            vals=[fit(tr,test),fit(subset,test),np.full(len(test),np.median([r['y'] for r in subset])),
                  fit(multi,test,False,True),fit(multi,test,True,True)]
            for i,r in enumerate(test):
                out.append(dict(arm=arm,h=h,id=r['id'],sid=r['sid'],paper=held,curve=r['curve'],y=r['y'],
                                pred={k:float(v[i])for k,v in zip(METHODS,vals)}))
    return out,logs

def score(rows):
    papers=sorted({r['paper'] for r in rows});groups=defaultdict(list)
    for r in rows:groups[r['paper']].append(r)
    cnt=np.array([len(groups[g])for g in papers]);draw=np.random.default_rng(SEED).integers(len(cnt),size=(5000,len(cnt)))
    denominator=cnt[draw].sum(axis=1)
    matrix=np.array([[sum(abs(r['pred'][k]-r['y']) for r in groups[p])for k in METHODS]for p in papers])
    mae=matrix.sum(axis=0)/len(rows);agg=matrix[draw].sum(axis=1)/denominator[:,None]
    def delta(i,j):
        return [float(mae[i]-mae[j]),*np.percentile(agg[:,i]-agg[:,j],[2.5,97.5]).tolist()]
    return dict(n=len(rows),papers=len(papers),mae=mae.tolist(),restrict=delta(0,1),features=delta(3,4))

def main():
    ap=argparse.ArgumentParser(description=__doc__)
    for k in ['wide','components','curves','alignment','eligibility','reference-script','studies','endpoint-script','out']:
        ap.add_argument('--'+k,type=Path,required=True)
    a=ap.parse_args();ep=module(a.endpoint_script)
    recipes,_,curves,_=ep.parts(a)
    import csv
    with a.curves.open(encoding='utf-8-sig')as f: lookup={r['curve_id']:r for r in csv.DictReader(f)}
    flat=[]
    for c in curves:
        raw=lookup[c['curve']];p=normalize(raw)
        if c['sid']=='34103913' and '-T02-' in c['curve'] and '+' in c['label']:p['alt']=True
        f=recipes[c['id']]
        for h,y in c['y'].items():
            flat.append(dict(id=c['id'],sid=c['sid'],label=c['label'],paper=c['paper'],fp=f['fingerprint'],X=f['X'],
                             h=h,y=y,curve=c['curve'],p=p,raw={k:raw[k] for k in ('test','medium','medium_ph','temp_c','apparatus','mwco_kda','agitation','volume_ml','series_condition')},
                             fig=c['figure'],url=c['url']))
    arms=['全条件',*GROUP]
    out=Parallel(n_jobs=4,prefer='threads')(delayed(folded)(p,flat,arms)for p in sorted({r['paper']for r in flat}))
    details=[r for d,_ in out for r in d];logs=[q for _,l in out for q in l]
    stats=[];coverage=[]
    for arm in arms:
        for h in (24,168):
            used=[r for r in comparison_rows(flat) if r['h']==h and (arm=='全条件' or arm in r['p']['groups'])]
            coverage.append([arm,h,len(used),len({r['id']for r in used}),len({r['paper']for r in used})])
            z=[r for r in details if r['arm']==arm and r['h']==h]
            if z:stats.append(dict(arm=arm,h=h,**score(z)))
    assert len({(r['arm'],r['h'],r['id']) for r in details})==len(details)
    kept={(r['curve'],r['h']) for r in comparison_rows(flat)}
    for r in flat:r['kept']=(r['curve'],r['h']) in kept;r.pop('X');r.pop('fp')
    with a.out.open('x',encoding='utf-8') as f:
        json.dump(dict(stats=stats,coverage=coverage,folds=logs,predictions=details,curves=flat,groups=GROUP,methods=METHODS,review=REVIEW),f,ensure_ascii=False,allow_nan=False)
    for r in stats:print(r['arm'],r['h'],r['n'],r['papers'],np.round(r['mae'],2),np.round(r['restrict'],2),np.round(r['features'],2))
if __name__=='__main__':main()

