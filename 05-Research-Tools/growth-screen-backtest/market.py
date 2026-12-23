"""Build daily, aligned tapes. No future industry/name/last trading day in selection."""
import json, sys
import numpy as np
import pandas as pd
from paths import ROOT, DATA, OUTPUT, CACHE, RESULTS, DAILY, FACTORS

BASE=DATA
ART=CACHE; ART.mkdir(parents=True, exist_ok=True)
OUT=RESULTS; OUT.mkdir(parents=True, exist_ok=True)
END='2026-11-27'

def export(df,name):df.to_csv(OUT/(name+'.csv'),index=False,encoding='utf-8-sig',float_format='%.8g')

def reference():
    if not (ART/'display.parquet').exists():
        q=pd.read_parquet(BASE/'clean/g_q.parquet',columns=['code','name','industry','report'])
        q.dropna(subset=['name']).sort_values('report').drop_duplicates('code',keep='last').to_parquet(ART/'display.parquet',index=False)
    for filename in ('master','shares','index'):
        path=ART/(filename+'.parquet')
        if path.exists():continue
        if filename=='master':
            a=pd.read_json(BASE/'raw/industry.jsonl',lines=True,dtype={'code':str})
            a['code']=a.code.str.zfill(6);a['sector']=a.em2016.str.split('-').str[1].fillna('未分类')
            a=a[['code','name','sector','csrc']].drop_duplicates('code').sort_values('code')
        elif filename=='shares':
            a=pd.read_json(BASE/'raw/equity_history.jsonl',lines=True)
            a['code']=a.SECUCODE.str[:6];a['day']=pd.to_datetime(a.END_DATE)
            a=a.rename(columns={'TOTAL_SHARES':'shares'})[['code','day','shares']].dropna()
            a=a[a.shares>0].drop_duplicates(['code','day']).sort_values('day')
        else:
            a=pd.read_csv(BASE/'clean/hs300_tr.csv',parse_dates=['date'])
            a=a[a.date.between('2009-01-01',END)]
        a.to_parquet(path,index=False)

def calendar():
    c=pd.read_parquet(ART/'index.parquet').set_index('date').close.sort_index().loc['2011-01-04':END]
    return c[(c.index.strftime('%m%d')!='0101')&(c.index!='2018-06-18')]
def names():
    m=pd.read_parquet(ART/'master.parquet').set_index('code').sort_index()
    if (ART/'display.parquet').exists():
        ref=pd.read_parquet(ART/'display.parquet').set_index('code');m['name']=m.name.fillna(ref.name)
    return m
def array(key):return np.load(ART/(key+'.npy'),mmap_mode='r')
def months():
    return [pd.Timestamp(y,m,1)+pd.offsets.MonthEnd(0) for y in range(2012,2027) for m in [4,8,10]]

def tape():
    reference(); idx=calendar().index; m=names(); codes=m.index
    shape=(len(idx),len(codes));raw=np.zeros(shape,'f');cl=np.zeros(shape,'f');op=np.zeros(shape,'f');amt=np.zeros(shape,'f')
    flags=np.zeros(shape,'int8');rows=[];extremes=[];first=[];deviation=[]
    pxfile=BASE/'clean/g_px_raw.parquet'
    external=pd.read_parquet(pxfile) if pxfile.exists() else None
    month_idx=idx.to_period('M');endmonth=np.flatnonzero(~month_idx.duplicated(keep='last'))[:-1]
    per=month_idx[endmonth]; ext=external.reindex(index=per,columns=codes).to_numpy() if external is not None else None
    # chronological loops per security: apply actions at first trade on or after the ex-date.
    for j,code in enumerate(codes):
        if j%1000==0:print('tape',j,flush=True)
        # One file per security code. Ticker changes must be reconciled in the input data;
        # true delisting/relisting gaps are deliberately not bridged here.
        path=DAILY/(code+'.parquet');fp=FACTORS/(code+'.json')
        if not path.exists():first.append(pd.NaT);rows.append((code,'missing',None,None,0,0,0));continue
        b=pd.read_parquet(path)
        b=b[(b.date<=idx[-1])&(b.close>0)&(b.open>0)&(b.amount>0)]
        first.append(b.date.min()); b=b[b.date>=idx[0]]
        if b.empty:rows.append((code,'inactive',None,None,0,0,0));continue
        ix=idx.get_indexer(b.date);bad=int((ix<0).sum());b=b.iloc[ix>=0];ix=ix[ix>=0];x=b.close.to_numpy(float);o=b.open.to_numpy(float)
        if not len(x):rows.append((code,'inactive',None,None,0,0,bad));continue
        x0=np.r_[x[0],x[:-1]];prev=b.prevclose.to_numpy(float)
        ref=np.where(prev>0,prev,x0);ratio=x0/ref;ratio[0]=1
        src='reference';disagreement=0
        if fp.exists():
            a=sorted(json.loads(fp.read_text(encoding='utf8')),key=lambda t:t['d'])
            dt=np.array([r['d'] for r in a],dtype='datetime64[D]');fac=np.r_[1.,[float(r['f']) for r in a]][dt.searchsorted(b.date.to_numpy('datetime64[D]'),side='right')]
            adj=fac/np.r_[fac[0],fac[:-1]]
            disagreement=int(((abs(adj/ratio-1)>.003)&(prev>0)).sum());src='factor'
            # Factor reconciles actions inside a suspension. Explicit exchange reference wins
            # if the factor source skipped an action and the reference normalises a large gap.
            use=(prev>0)&(abs(adj-1)<1e-7)&(abs(x/x0-1)>.215)&(abs(x/ref-1)<.21)
            adj[use]=ratio[use];ratio=adj
        f=ratio.cumprod();f/=f[0];r=x/x0*ratio-1;gap=o/x0*ratio-1
        for k in np.flatnonzero((abs(r)>.22)&(ix>0)):
            extremes.append((code,idx[ix[k]],x0[k],x[k],prev[k],ratio[k],r[k],ix[k]-ix[k-1]))
        # First five trading days after IPO are irrelevant: entry requires two years' history.
        lim=np.where((code.startswith('68'))|((code.startswith('30'))&(idx[ix]>='2020-08-24')),0.20,0.10)
        locked=(abs(gap)>=lim-.002)|(abs(abs(gap)-.05)<=.001)
        flags[ix,j]=np.where(locked & (gap>0),2,np.where(locked & (gap<0),3,1)) # 1 both; 2 sell only; 3 buy only
        amt[ix,j]=b.amount; raw[ix,j]=x
        # Mark a suspension flat for 59 market sessions, then zero. Keep units so any
        # later resumption is credited; no last-trade-date look-ahead or automatic sale.
        t=np.arange(len(idx));loc=np.searchsorted(ix,t,'right')-1;ok=(loc>=0)&(t-ix[loc]<60)
        cl[ok,j]=(x*f)[loc[ok]];op[:,j]=cl[:,j];op[ix,j]=o*f
        rows.append((code,src,idx[ix[0]],idx[ix[-1]],len(ix),disagreement,bad))
        if ext is not None:
            last=np.searchsorted(ix,endmonth,'right')-1
            z=np.where((last>=0)&(month_idx[ix[last]]==per),x[last],np.nan);valid=np.isfinite(z)&np.isfinite(ext[:,j]);error=abs(z-ext[:,j])>.011
            deviation.append((code,valid.sum(),(valid&error).sum(),(valid&error&(per.year>=2012)).sum()))
    for key,arr in [('raw',raw),('close',cl),('open',op),('amount',amt),('flags',flags)]:np.save(ART/key,arr)
    meta=pd.DataFrame(rows,columns=['code','source','start','last','trades','ref_diff','off_calendar']);meta['ipo']=first
    meta.to_parquet(ART/'meta.parquet',index=False);export(meta,'行情覆盖')
    export(pd.DataFrame(extremes,columns=['code','day','prev_raw','raw','prevclose','factor_ratio','ret','gap_days']),'异常行情逐笔')
    if deviation:export(pd.DataFrame(deviation,columns=['code','comparable','error','error_from_2012']),'月线核对')
    print(meta.groupby('source').agg({'code':'size','trades':'sum','ref_diff':'sum','off_calendar':'sum'}));print('extremes',len(extremes))

def mkt_data():
    cal=calendar().index;u=names();cl=array('close');amt=array('amount');raw=array('raw');
    meta=pd.read_parquet(ART/'meta.parquet').set_index('code').loc[u.index];ss=pd.read_parquet(ART/'shares.parquet')
    # Daily all-traded-stock equal-weight return for the event reaction proxy only.
    daily=np.zeros(len(cal))
    for i in range(1,len(cal)):
        k=(cl[i-1]>0)&(amt[i]>0)
        if k.any(): daily[i]=np.mean(cl[i,k]/cl[i-1,k]-1)
    market=(1+daily).cumprod(); np.save(ART/'market',market)
    parts=[]
    for dt in months():
        t=cal.searchsorted(dt,'right')-1;h=cal.searchsorted(dt-pd.DateOffset(months=6),'right')-1
        z=u.copy();z['cut']=dt;z['age2']=meta.ipo<=dt-pd.DateOffset(years=2);z['bar']=raw[t];z['days20']=(amt[t-19:t+1]>0).sum(axis=0)
        z['liq']=np.median(amt[t-19:t+1],axis=0);z['px']=cl[t];z['mom']=cl[t]/np.where(cl[h]>0,cl[h],np.nan)-1
        z['relhigh']=cl[t]/np.where(cl[t]>0,cl[t-241:t+1].max(axis=0),np.nan)
        z['shares']=ss[ss.day<=dt].drop_duplicates('code',keep='last').set_index('code').shares;z['cap']=z.bar*z.shares
        z['live']=(z.age2 & (z.days20>=15)&(z.liq>=2e7)&(z.cap>=2e9)&(z.bar>0));z['already_gone']=meta['last']<cal[-1]-pd.Timedelta('90D')
        parts.append(z.reset_index())
    pd.concat(parts,ignore_index=True).to_parquet(ART/'market.parquet',index=False)

if __name__=='__main__':
    if '--features' not in sys.argv:tape()
    mkt_data()
