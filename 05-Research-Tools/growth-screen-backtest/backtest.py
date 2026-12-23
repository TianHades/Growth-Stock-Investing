"""Frozen portfolios, executable daily simulation and cohort tests. Weights use signal-time data only."""
import numpy as np,pandas as pd
from market import ART,OUT,calendar,names,months,export,array

CUTS=months()
# Importing this module must not require a compiled tape: the synthetic unit tests
# import trade/pick from here. With data present these are the same frozen arrays.
CAL=calendar().index if (ART/'index.parquet').exists() else None
ENTRIES=np.array([CAL.searchsorted(d,'right')+1 for d in CUTS]) if CAL is not None else None
SEGS={'早段':(0,18),'隔离':(18,24),'留出':(24,45),'全程':(0,45)}
SEED=20261221

def pick(d):
    """Return ordered row indices for one cutoff."""
    def top(z,col,n=40):return z.sort_values([col,'code'],ascending=[False,True]).head(n).index.to_numpy()
    h=d[d.screen];res={'pool':d.index.to_numpy(),'earn40':d.index[d.y_earn>.4].to_numpy()}
    for col in ['triple','single','low','trend','screen']:res[col]=d.index[d[col]].to_numpy()
    for col in ['G','Q','V','M']:res[col]=top(d,col)
    for col in ['growth','garp']:
        for n in [20,40,80]:res[col+('' if n==40 else str(n))]=top(h,col,n)
    return res

def match(d,picks,style=False):
    # Negative control, not a tradable signal: contemporary sector labels unavailable.
    rest=d.drop(picks);z=d.loc[picks];a=np.log(rest.cap.to_numpy());b=rest.sector.to_numpy();controls=[];same=[]
    if style:vr=rest.V.to_numpy();mr=rest.M.to_numpy()
    for row in z.itertuples():
        penalty=abs(a-np.log(row.cap))
        if style:penalty=penalty+3*abs(vr-row.V)+2*abs(mr-row.M)
        best=np.argmin(penalty+100*(b!=row.sector));controls.append(rest.index[best]);same.append(b[best]==row.sector)
    return np.array(controls,dtype=int),same

def selections(z):
    weights={};groups={};pairs=[]
    for dt,d in z.groupby('cut',sort=True):
        selected=pick(d)
        for model in ['growth','garp']:
            for style in [False,True]:
                paired,same=match(d,selected[model],style);key=model+('_style' if style else '_pair');selected[key]=paired
                for x,y,s in zip(selected[model],paired,same):pairs.append((dt,key,z.at[x,'code'],z.at[y,'code'],s,z.at[x,'cap']/z.at[y,'cap']))
        for model,idx in selected.items():
            groups.setdefault(model,[]).append(idx)
            n={'growth20':20,'growth80':80,'garp20':20,'garp80':80}.get(model,40)
            if model in ['pool','earn40','triple','single','trend','low','screen']:n=max(1,len(idx))
            w=z.loc[idx,'code'].value_counts(sort=False)/n;weights.setdefault(model,[]).append(w)
    export(pd.DataFrame(pairs,columns=['cut','model','code','control','same_sector','cap_ratio']),'配对明细')
    return weights,groups

def trade(units,cash,op,flag,w,buyfee,sellfee,pending):
    # Target amounts at the current open; existing illiquid units are not sold for fictitious cash.
    pre=cash+units@op
    if w is not None:
        target=np.divide(w*pre,op,out=np.zeros_like(units),where=op>0)
        wants=np.maximum(target-units,0);pending=np.maximum(units-target,0)
    else:wants=np.zeros_like(units)
    sold=np.where((flag==1)|(flag==2),pending,0.);sell=sold@op;units=units-sold;cash+=sell*(1-sellfee)
    pending=pending-sold;buyable=(flag==1)|(flag==3);blocked=int(((w>0)&~buyable).sum()) if w is not None else 0
    orders=np.where(buyable,wants,0.);requested=orders@op
    if requested>0:orders*=min(1.,max(cash,0)/(requested*(1+buyfee)))
    buy=orders@op;units+=orders;cash-=buy*(1+buyfee)
    assert cash>=-1e-7 and units.min(initial=0)>=-1e-9
    return units,max(cash,0.),pending,buy/pre,sell/pre,blocked

def simulate(wts,model,delay=0,multiple=1.,blacklist=None):
    codes=names().index;wc=pd.DataFrame(wts).fillna(0.)
    if blacklist is not None:wc=wc.drop(columns=blacklist,errors='ignore') # leave cash, no reselection
    cols=codes.get_indexer(wc.columns);assert (cols>=0).all() and wc.sum(axis=1).max()<=1.000001
    op=array('open');cl=array('close');flag=array('flags');matrix=wc.to_numpy(float);when=dict(zip(ENTRIES+delay,range(len(CUTS))))
    cash=1.;units=np.zeros(len(cols));pending=units.copy();rows=[];trades=[];attrs=[]
    for t in range(ENTRIES[0],len(CAL)):
        i=when.get(t);b=s=skip=0
        if i is not None or pending.any():
            w=matrix[i] if i is not None else None
            before=units.copy();prices=op[t,cols].astype(float);gross=cash+before@prices
            units,cash,pending,b,s,skip=trade(units,cash,prices,flag[t,cols],w,.002*multiple,.003*multiple,pending)
            if model in ('garp','growth') and not delay and multiple==1 and blacklist is None:
                for k in np.flatnonzero(abs(units-before)>1.e-13):
                    trades.append((CAL[t],model,wc.columns[k],(units[k]-before[k])*prices[k]/gross,units[k]*prices[k]/gross))
        value=units*cl[t,cols];nav=cash+value.sum()
        if model in ('garp','growth') and not delay and multiple==1 and blacklist is None and t>ENTRIES[0]:
            # Daily P&L attribution split into overnight on old units and intraday on new.
            prev_units=before if i is not None or b or s else units
            diff=prev_units*(op[t,cols].astype(float)-cl[t-1,cols])+units*(cl[t,cols].astype(float)-op[t,cols])
            attrs.append(diff/rows[-1][1])
        elif t==ENTRIES[0] and model in ('garp','growth') and not delay and multiple==1 and blacklist is None:
            attrs.append(units*(cl[t,cols].astype(float)-op[t,cols]))
        rows.append((CAL[t],nav,cash/nav,b,s,skip,(pending>0).sum(),int((value>0).sum())))
    x=pd.DataFrame(rows,columns=['date','nav','cash','buy','sell','miss','pending','n']).set_index('date')
    if attrs:
        a=pd.DataFrame(attrs,index=x.index,columns=wc.columns);a.to_parquet(ART/(model+'_pnl.parquet'))
        export(pd.DataFrame(trades,columns=['date','model','code','change_weight','after_weight']),model+'_交易')
    return x

def bounds(lo,hi):return ENTRIES[lo],ENTRIES[hi] if hi<len(CUTS) else len(CAL)
def stats(x,lo,hi):
    start,end=bounds(lo,hi);s=x.loc[CAL[start]:CAL[end-1]];init=x.nav.loc[CAL[start-1]] if CAL[start-1] in x.index else 1.
    val=np.r_[1.,s.nav.to_numpy()/init];r=val[1:]/val[:-1]-1;years=(CAL[end-1]-CAL[start-1]).days/365.25
    v=dict(start=CAL[start],end=CAL[end-1],years=years,total=val[-1]-1,cagr=val[-1]**(1/years)-1,mdd=(val/np.maximum.accumulate(val)-1).min(),
           vol=r.std(ddof=1)*np.sqrt(242),sharpe0=r.mean()/r.std(ddof=1)*np.sqrt(242) if r.std()>0 else np.nan)
    if 'buy' in s:v.update(turn=(s.buy.sum()+s.sell.sum())/(2*years),cash=s.cash.mean(),miss=s.miss.sum(),names=s.n.mean(),pending_max=s.pending.max())
    return v

def realised_prices(z):
    ix=names().index.get_indexer(z.code);t=np.asarray([ENTRIES[CUTS.index(dt)] for dt in z.cut]);op=array('open');cl=array('close');flag=array('flags')
    entry=op[t,ix];blocked=~np.isin(flag[t,ix],[1,3]);z['blocked']=blocked
    for h in (1,3,6):
        nxt=dict(zip(CUTS[:-h],ENTRIES[h:]));end=z.cut.map(nxt).fillna(-1).astype(int).to_numpy();mature=end>0
        # Cohort market value at next reference open, not a simulated liquidation.
        v=op[end,ix];r=v/np.where(entry>0,entry,np.nan)-1;z['ret'+str(h)]=np.where(mature,np.where(blocked,0.,r),np.nan)
    z['double']=(z.ret3>=1).astype(float).where(z.ret3.notna());z['half']=(z.ret3<=-.5).astype(float).where(z.ret3.notna())
    return z

def cohorts(z,groups):
    rows=[];detail=[]
    for model,bycut in groups.items():
        for dt,ii in zip(CUTS,bycut):
            d=z.loc[ii];n=len(d);v=dict(cut=dt,model=model,n=n,distinct=d.code.nunique())
            for k in ('hit','hit2','delayed_hit','miss_fin','ret1','ret3','ret6','double','half','blocked','already_gone','G','Q','V','M'):
                v[k]=d[k].mean()
            for k in ('ret3','cap','pe','t_rev','t_core','f_rev','f_core','mom','cash','roe'):
                v[k+'_med']=d[k].dropna().median() if d[k].notna().any() else np.nan
            v['sectors']=d.sector.nunique();v['topsector']=d.sector.value_counts(normalize=True).max();rows.append(v)
            if model in ('growth','garp','triple'):
                e=d.copy();e['model']=model;e['order']=np.arange(1,len(e)+1);detail.append(e)
    a=pd.DataFrame(rows);export(a,'批次检验');export(pd.concat(detail,ignore_index=True),'逐期入选及后验')
    return a

def report_perf(book):
    rows=[];period=[];yearly=[];base=calendar();book['hs300']=pd.DataFrame({'nav':base/base.iloc[ENTRIES[0]-1]})
    for model,x in book.items():
        for segment,(a,b) in SEGS.items():rows.append(dict(model=model,segment=segment,**stats(x,a,b)))
        for j,dt in enumerate(CUTS):period.append(dict(model=model,cut=dt,ret=stats(x,j,j+1)['total']))
        v=x.nav.loc[CAL[ENTRIES[0]]:].pct_change();v.iloc[0]=x.nav.loc[CAL[ENTRIES[0]]]-1
        for y,r in v.groupby(v.index.year):yearly.append((model,y,(1+r).prod()-1))
    metrics=pd.DataFrame(rows);export(metrics,'组合区间');export(pd.DataFrame(period),'持有期净回报');export(pd.DataFrame(yearly,columns=['model','year','ret']),'自然年净回报')
    nav=pd.DataFrame({k:x.nav for k,x in book.items()}).loc[CAL[ENTRIES[0]]:];export(nav.reset_index(),'日净值')
    return metrics

def run():
    z=realised_prices(pd.read_parquet(ART/'panel.parquet'));weights,groups=selections(z)
    z.to_parquet(ART/'observations.parquet',index=False);coh=cohorts(z,groups);book={}
    for model,w in weights.items():
        x=simulate(w,model);book[model]=x
        if model in ['growth','garp','pool','triple']:
            book[model+'_cost2']=simulate(w,model,multiple=2);book[model+'_delay']=simulate(w,model,delay=5)
        if model in ['growth','garp']:
            a=pd.read_parquet(ART/(model+'_pnl.parquet')).loc[CAL[ENTRIES[24]]:].sum().sort_values(ascending=False)
            export(a.rename('sum_daily_contribution').rename_axis('code').reset_index(),model+'_贡献')
            for n in [1,5,10]:book[model+'_omit'+str(n)]=simulate(w,model,blacklist=a.index[:n])
            export(x.reset_index(),model+'_执行')
    met=report_perf(book);print(met[met.segment=='留出'][['model','cagr','mdd','turn','cash']].round(4).to_string(index=False))
    print(coh[coh.cut>=CUTS[24]].groupby('model')[['hit','hit2','delayed_hit','ret3','double','half']].mean().round(4))
    return z,coh,book

if __name__=='__main__':run()
