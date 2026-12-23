"""Test whether new reports help eliminate names. No extra data or reranking on hindsight."""
import sys
from pathlib import Path
import pandas as pd
import numpy as np
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from market import ART, OUTPUT, names, array
from panel import load, financial, label_ends
from backtest import pick, realised_prices, CUTS, CAL, ENTRIES, simulate, stats
from validate import apr
from evidence import blocks

TRACK = OUTPUT / 'tracking'
TRACK.mkdir(parents=True, exist_ok=True)

def save(d, name):
    d.to_csv(TRACK/(name+'.csv'), index=False, encoding='utf-8-sig', float_format='%.10g')

def prepare():
    z=pd.read_parquet(ART/'observations.parquet')
    q=financial(load()); d=label_ends(q[q.code.isin(names().index)].copy())
    d['known']=d['asof'].notna() & (d['asof']<=d.cut)
    d['confirm']=d.known & (d.g_rev>=.15) & (d.g_core>0)
    d['red']=(d.dgm<-.03)&((d.ar_growth>d.t_rev+.2)|(d.inv_growth>d.t_rev+.2))
    d['quality']=d.confirm & (d.tt_cf>0) & ~d.red
    d['keep']=d.known & (d.g_rev>0) & (d.one_core>0) & (d.tt_cf>0)
    d=d[['cut','code','known','confirm','red','quality','keep','g_rev','g_core','dgm','tt_cf','tt_core','one_core','hit','hit2','delayed_hit','f_rev','f_core','notice']].copy()
    d['in_pool']=pd.MultiIndex.from_frame(d[['cut','code']]).isin(pd.MultiIndex.from_frame(z[['cut','code']]))
    for label in ['hit','hit2','delayed_hit']:
        d.loc[~d.known & d[label].notna(),label]=0
    assert not d.duplicated(['cut','code']).any()
    bydate={t:g.set_index('code') for t,g in d.groupby('cut')}
    pools={k:[] for k in ['提速','成长40']}
    for t,g in z.groupby('cut',sort=True):
        pools['提速'].append(g[apr(g)].set_index('code'))
        pools['成长40'].append(g.loc[pick(g)['growth']].set_index('code'))
    ledger=[]
    for key, batches in pools.items():
        assert len(batches)==len(CUTS)
        for i, orig in enumerate(batches[:-1]):
            for step in (1,2):
                if i+step>=len(CUTS):continue
                p=bydate[CUTS[i+step]].loc[orig.index].copy()
                p['name']=orig.name;p['origin']=CUTS[i];p['initial_rev']=orig.g_rev;p['initial_core']=orig.g_core
                p['step']=step;p['src']=key;p['first_ok']=bydate[CUTS[i+1]].loc[orig.index,'quality']
                p['passed']=p.quality&p.first_ok;p['before']=orig.ret1.astype('float64') if step==1 else np.nan
                p['first_eligible']=orig.tt_core>0
                ledger.append(p.reset_index())
    panel=realised_prices(pd.concat(ledger,ignore_index=True))
    # No backfilling: record even an untradeable or unreported old candidate.
    assert not panel.duplicated(['src','origin','step','code']).any()
    assert ((panel.cut>panel.origin)&(panel['known']|(panel.confirm==False))).all()
    save(panel,'原名单全程跟踪');return pools,bydate,panel

def cohorts(panel):
    periods=[]; late=CUTS[24]
    for (key,t,s),g in panel.groupby(['src','cut','step']):
        for tag,mask in [('旧名单',np.ones(len(g),bool)),('营业延续' if s==1 else '只过首轮不再筛',g.confirm if s==1 else g.first_ok),('通过复核',g.passed),('排除',~g.passed)]:
            sub=g[mask]
            periods.append(dict(src=key,cut=t,step=s,group=tag,n=len(sub),all_n=len(g),kept=len(sub)/len(g),
                        hit=sub.hit.mean(),delay=sub.delayed_hit.mean(),hit2=sub.hit2.mean(),ret=sub.ret3.mean(),
                        before=sub.before.mean(),double=sub.double.mean(),half=sub.half.mean(),failed_reentry=(~sub.in_pool).sum(),
                        n_hit=sub.hit.sum(min_count=1),n_double=sub.double.sum(min_count=1),n_half=sub.half.sum(min_count=1),
                        all_hit=g.hit.sum(min_count=1),all_double=g.double.sum(min_count=1),all_half=g.half.sum(min_count=1)))
    c=pd.DataFrame(periods);save(c,'分批复核');c=c[c.cut>=late];summary=[]
    for (src,step,group),g in c.groupby(['src','step','group']):
        r=dict(src=src,step=step,group=group,n=g.n.mean(),empty=int((g.n==0).sum()),n_hit=g.n_hit.sum(),n_double=g.n_double.sum(),n_half=g.n_half.sum(),
               double_capture=g.n_double.sum()/max(1,g.all_double.sum()),hit_capture=g.n_hit.sum()/max(1,g.all_hit.sum()),
               outside_pool=g.failed_reentry.sum(),before=g.before.mean())
        for col in ['hit','delay','hit2','ret','half','double']:
            r[col]=g[col].mean()
            if col in ('ret','hit'):
                base=c[(c.src==src)&(c.step==step)&(c.group=='旧名单')].set_index('cut')[col]
                gap=(g.set_index('cut')[col]-base).dropna();lo,hi=blocks(gap,3)
                r.update({col+'_wins':(gap>0).sum(),col+'_periods':len(gap),col+'_gap':gap.mean(),col+'_lo':lo,col+'_hi':hi})
        summary.append(r)
    v=pd.DataFrame(summary);save(v,'后段筛选效果');print(v[['src','step','group','n','hit','delay','ret','ret_gap','ret_lo','ret_hi','ret_wins','ret_periods','before','double','half','n_double','n_half','n_hit']].round(4).to_string(index=False),flush=True)

def targets(s,n=None):
    return pd.Series(1/(n or max(1,len(s))),index=list(s),dtype=float)

def seat_plan(candidates,keeps,lo,size,seed=None):
    rng=np.random.default_rng(seed) if seed is not None else None
    slots=[]; w=[]; detail=[]
    for i,t in enumerate(CUTS):
        if i<lo:w.append(targets([]));continue
        keep=[code for code in slots if code in keeps[i]]
        free=size-len(keep);available=[code for code in candidates[i] if code not in keep]
        if rng is not None and len(available)>free:
            added=list(rng.choice(available,free,replace=False))
        else:added=available[:free]
        slots=keep+added;w.append(targets(slots,size))
        if rng is None:
            for code in slots:detail.append(dict(cut=t,code=code,status='留任' if code in keep else '新进'))
    return w,detail

def accounts(pools,bydate,panel,draws=400):
    results=[];lottery=[];records=[];nav={};years=[]
    keeps=[set(bydate[t].index[bydate[t].keep]) for t in CUTS]
    def run(src,met,w,lo,hi,stage):
        w=[targets([]) for _ in range(lo)]+w[lo:]
        v=simulate(w,'follow');r=stats(v,lo,hi)
        results.append(dict(src=src,model=met,stage=stage,**r))
        if stage=='后段':
            nav[src+'_'+met]=v.nav.loc[CAL[ENTRIES[24]-1]:]
            f=nav[src+'_'+met].pct_change().dropna();
            for y,b in f.groupby(f.index.year):years.append(dict(src=src,model=met,year=y,ret=(1+b).prod()-1))
    for src,batches in pools.items():
        plans={k:[] for k in ['新名单','旧名单','营业延续','通过复核','等待两轮','各半']};candidates=[]
        for i,t in enumerate(CUTS):
            h=panel[(panel.src==src)&(panel.cut==t)]
            first=h[h.step==1];kept=first[first.passed].copy();second=h[(h.step==2)&h.passed]
            now=targets(batches[i].index);old=targets(first.code);op=targets(first[first.confirm].code);good=targets(kept.code)
            for label,w in [('新名单',now),('旧名单',old),('营业延续',op),('通过复核',good),('等待两轮',targets(second.code)),('各半',now.add(good,fill_value=0)/2)]:plans[label].append(w)
            kept['floor']=np.minimum(kept.initial_rev,kept.g_rev)
            candidates.append(kept.sort_values(['floor','code'],ascending=[False,True]).code.tolist())
        for lo,hi,stage in [(2,24,'前段含隔离'),(24,45,'后段')]:
            for key,w in plans.items():run(src,key,w,lo,hi,stage)
            for size in [4,8,12]:
                w,detail=seat_plan(candidates,keeps,lo,size);run(src,str(size)+'席延续',w,lo,hi,stage)
                if stage=='后段' and size==8:records.extend([dict(src=src,**x) for x in detail])
    v=pd.DataFrame(results);save(v,'账户对照');save(pd.DataFrame(records),'八席进退');save(pd.DataFrame(nav).reset_index(),'后段净值');save(pd.DataFrame(years),'年度收益');print(v[['src','model','stage','cagr','mdd','turn','cash','names']].round(4).to_string(index=False),flush=True)
    for src in pools:
        candidates=[]
        for t in CUTS:
            good=panel[(panel.src==src)&(panel.cut==t)&(panel.step==1)&panel.passed]
            candidates.append(sorted(good.code))
        for j in range(draws):
            w,_=seat_plan(candidates,keeps,24,8,20261221+j);x=simulate(w,'random8');r=stats(x,24,45)
            lottery.append(dict(src=src,path=j,**r))
    h=pd.DataFrame(lottery);save(h,'同规则随机补位');print(h.groupby('src')[['cagr','mdd','cash']].quantile([.05,.25,.5,.75,.95]).round(4).to_string(),flush=True)
    for src,g in h.groupby('src'):
        print(src,'better than same time confirmed:',(g.cagr>v.query('src==@src and model=="通过复核" and stage=="后段"').iloc[0].cagr).mean(), 'better than fresh:',(g.cagr>v.query('src==@src and model=="新名单" and stage=="后段"').iloc[0].cagr).mean(),flush=True)

if __name__=='__main__':
    pools,dates,panel=prepare();cohorts(panel);accounts(pools,dates,panel)
