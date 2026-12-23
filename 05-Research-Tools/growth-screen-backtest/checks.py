"""Data quality and point-in-time caveats: stress tests that do not fit parameters."""
import numpy as np,pandas as pd
from market import ART,OUT,ROOT,export,names,calendar,array
from backtest import CUTS,CAL,ENTRIES,simulate,stats,pick,SEGS
from panel import load,financial,score,reaction,label_ends

def lagged():
    # Deliberately stale inputs: NOT a replacement for genuine as-published snapshots.
    # Keep only rows where the provider's stored update dates for the entire window
    # are on or before the decision date. Recompute the universe, never condition on current profits.
    a=load();u=(a[['ui','ub','uc']].max(axis=1,skipna=False)-pd.Timestamp('1990-01-01')).dt.days
    a['lastupd']=pd.to_datetime(u.rolling(9).max().where(a.code==a.code.shift(8)),unit='D',origin='1990-01-01')
    a=financial(a);raw=label_ends(a)[['cut','code','hit','hit2','delayed_hit']].copy()
    a['cut']=a.cut+pd.DateOffset(years=1);a=a[(a.ORG_TYPE=='通用')&(a['asof']<=a.cut)&(a.lastupd<=a.cut)&(a.equity>0)&(a.tt_core>0)&(a.tt_earn>0)&(a.tt_rev>0)]
    m=pd.read_parquet(ART/'market.parquet');z=m[m.live].merge(a,on=['cut','code'],validate='1:1')
    z=z[z.cut>=CUTS[24]].copy();z['reaction']=reaction(z);z=score(z)
    # Labels for t+4 to t+8 relative to the original t (current t+4 to next year t+8).
    z=z.drop(columns=['hit','hit2','delayed_hit']).merge(raw,on=['cut','code'],how='left',validate='1:1')
    from validate import apr
    rows=[];w={k:[pd.Series(dtype=float)]*24 for k in ['growth','garp','pool','small','APR']}
    for t,d in z.groupby('cut'):
        p=pick(d);p['APR']=d.index[apr(d)];p['small']=d.index[d.cap<2e10]
        for k in w:
            sub=d.loc[p[k]];rows.append([t,k,len(sub),sub.hit.mean(),sub.hit2.mean(),sub.delayed_hit.mean()]);w[k].append(sub.code.value_counts()/(max(1,len(sub)) if k in ['pool','APR','small'] else 40))
    out=pd.DataFrame(rows,columns=['cut','model','n','hit','hit2','delayed_hit']);export(out,'晚一年且更新日已过');print(out.groupby('model')[['n','hit','hit2','delayed_hit']].mean())
    results=[]
    for k in w:
        x=simulate(w[k],'stale_'+k);results.append(dict(model=k,**stats(x,24,45)))
    export(pd.DataFrame(results),'旧信息收益');print(pd.DataFrame(results)[['model','cagr','mdd']])

def limits():
    z=pd.read_parquet(ART/'observations.parquet');rows=[];picks=[]
    for t,d in z.groupby('cut'):
        j=CUTS.index(t);sel=pick(d)
        for k in ['growth','garp','pool','triple']:
            q=d.loc[sel[k]];picks.append(q[['code','cut','report','notice','updated','name','sector','late_update','already_gone','blocked']].assign(model=k))
            rows.append([t,k,len(q),q.blocked.sum(),q.late_update.sum(),q.already_gone.sum(),q.sector.value_counts(normalize=True).max(),q.g_rev.isna().sum(),q.t_core.isna().sum(),q.reaction.isna().sum()])
    out=pd.DataFrame(rows,columns=['cut','model','n','blocked','late_update','gone','max_sector','missing_g_rev','missing_t_core','missing_reaction']);export(out,'时点核查')
    x=pd.concat(picks,ignore_index=True);print(out.groupby('model').sum(numeric_only=True))
    # Any large market gaps during actual ownership? Use trade-matched dates, not future labels.
    gaps=pd.read_csv(OUT/'异常行情逐笔.csv',dtype={'code':str},parse_dates=['day']);sus=[]
    for k in ['growth','garp']:
        trades=pd.read_csv(OUT/(k+'_交易.csv'),dtype={'code':str},parse_dates=['date']);trades=trades.sort_values('date')
        if not gaps.empty:
            a=pd.merge_asof(gaps.sort_values('day'),trades,left_on='day',right_on='date',by='code',allow_exact_matches=False)
            sus.append(a[a.after_weight>0]);
    if sus:export(pd.concat(sus),'持有期间异常跳变')
    export(x[(x.model!='pool')&x.already_gone],'后续长期消失入选记录')

def pool_strength():
    z=pd.read_parquet(ART/'observations.parquet');z=z[z.cut>=CUTS[24]];items=[]
    for dt,d in z.groupby('cut'):
        p=pick(d)
        for model in ('growth','garp','triple','single','screen','pool'):
            sub=d.loc[p[model]]
            for label in ('hit','hit2','double'):
                if not d[label].notna().any():continue
                items.append([dt,model,label,len(sub),d[label].sum(),sub[label].sum(),sub[label].mean(),sub[label].sum()/max(1,d[label].sum())])
    out=pd.DataFrame(items,columns=['cut','model','label','size','all_success','found','precision','recall']);export(out,'命中与召回')
    print(out.groupby(['label','model'])[['precision','recall']].mean().round(4))

if __name__=='__main__':limits();pool_strength();lagged()
