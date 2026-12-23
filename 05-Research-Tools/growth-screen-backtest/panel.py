"""Accounting time grid, information gates, realised labels and frozen screen definitions."""
import numpy as np,pandas as pd
from market import ART,DATA,OUT,array,calendar,names,export

RENAME={'TOTAL_OPERATE_INCOME':'rev','OPERATE_COST':'cost','PARENT_NETPROFIT':'earn','DEDUCT_PARENT_NETPROFIT':'core',
        'NETCASH_OPERATE':'cf','CONSTRUCT_LONG_ASSET':'capex','TOTAL_ASSETS':'assets','TOTAL_PARENT_EQUITY':'equity',
        'ACCOUNTS_RECE':'ar','INVENTORY':'inv','CONTRACT_LIAB':'orders','TOTAL_LIABILITIES':'liab','SHARE_CAPITAL':'capital'}

def load():
    parts=[];audit=[]
    for tag,k in zip(['GINCOME','GBALANCE','GCASHFLOW'],['i','b','c']):
        files=sorted(DATA.glob(tag+'_*.parquet'));assert len(files)==79,(tag,len(files))
        import pyarrow as pa,pyarrow.parquet as pq
        z=pa.concat_tables([pq.read_table(p) for p in files],promote_options='permissive').to_pandas().rename(columns=RENAME)
        z['code']=z.SECUCODE.str[:6];z['report']=pd.to_datetime(z.REPORT_DATE);z['q']=z.report.dt.to_period('Q')
        z['n'+k]=pd.to_datetime(z.NOTICE_DATE,errors='coerce');z['u'+k]=pd.to_datetime(z.UPDATE_DATE,errors='coerce')
        z.loc[z['n'+k]<=z.report,'n'+k]=pd.NaT
        audit.append(z.groupby('q').agg(size=('code','size'),notice=('n'+k,'count')).add_prefix(tag+'_'))
        z=z.set_index(['code','q']);assert z.index.is_unique
        parts.append(z[['n'+k,'u'+k]+[j for j in list(RENAME.values())+['ORG_TYPE'] if j in z]])
    export(pd.concat(audit,axis=1).reset_index(),'三表覆盖')
    a=pd.concat(parts,axis=1);codes=a.index.get_level_values(0).unique().sort_values()
    idx=pd.MultiIndex.from_product([codes,pd.period_range('2007Q1','2026Q3',freq='Q')],names=['code','q'])
    a=a.reindex(idx).reset_index();a['report']=a.q.dt.to_timestamp('Q');a['quarter']=a.q.dt.quarter
    a['notice']=a[['ni','nb','nc']].max(axis=1,skipna=False);a['updated']=a[['ui','ub','uc']].max(axis=1)
    return a

def ratio(x,y):return x/y.where(y>0)
def financial(a):
    key=a.code
    def lag(x,n):return x.groupby(key,sort=False).shift(n)
    def roll(x,n,stat='sum'):
        # Every ticker has a full calendar; clamp the first n-1 periods of every block.
        return getattr(x.rolling(n),stat)().where(key==key.shift(n-1))
    def growth(x,n=4):return ratio(x,lag(x,n))-1
    for col in ['rev','core','earn','cost','cf','capex']:
        x=a[col];q=x.where(a.quarter==1,x-lag(x,1));tt=roll(q,4)
        a['one_'+col]=q;a['tt_'+col]=tt
        if col in ('rev','core','earn'):
            a['y_'+col]=growth(x);a['g_'+col]=growth(q);a['t_'+col]=growth(tt)
    a['minr']=roll(a.g_rev,4,'min');a['core_inc']=ratio(a.tt_core-lag(a.tt_core,4),lag(a.assets,4))
    a['roe']=ratio(a.tt_core,(a.equity+lag(a.equity,4))/2);a['cfa']=ratio(a.tt_cf,a.assets);a['cash']=ratio(a.tt_cf,a.tt_earn)
    a['gm']=1-ratio(a.tt_cost,a.tt_rev);a['dgm']=a.gm-lag(a.gm,4);a['purity']=ratio(a.tt_core,a.tt_earn)
    a['ar_growth']=growth(a.ar);a['inv_growth']=growth(a.inv);a['order_growth']=growth(a.orders)
    a['newhigh']=(a.tt_core>roll(lag(a.tt_core,1),4,'max'))&(a.tt_rev>roll(lag(a.tt_rev,1),4,'max'))
    a['past4core']=lag(a.tt_core,4);a['past4rev']=lag(a.tt_rev,4);a['last_rg']=lag(a.g_rev,1);a['last_kg']=lag(a.g_core,1)
    a['asof']=pd.to_datetime(roll((a.notice-pd.Timestamp('1990-01-01')).dt.days,9,'max'),unit='D',origin='1990-01-01')
    # Forward columns are never inputs to ranking. Strict counts include missing/ended listings as misses.
    a['f_rev']=ratio(lag(a.tt_rev,-4),a.tt_rev)-1;a['f_core']=ratio(lag(a.tt_core,-4),a.tt_core)-1
    a['f2_rev']=ratio(lag(a.tt_rev,-8),a.tt_rev)-1;a['f2_core']=ratio(lag(a.tt_core,-8),a.tt_core)-1
    a['npos']=lag(roll((a.g_rev>0).astype(float),4),-4)
    a['hit']=((a.f_rev>=.20)&(a.f_core>=.25)&(a.npos>=3)).astype(float)
    a['hit2']=((a.f_rev>0)&(a.f_core>0)&(a.f2_rev>=1.15**2-1)&(a.f2_core>=1.20**2-1)).astype(float)
    a['delayed_hit']=lag(a.hit,-1);a['miss_fin']=(a.f_rev.isna()|a.f_core.isna()).astype(float)
    for n,cols in [(4,['hit','miss_fin']),(5,['delayed_hit']),(8,['hit2'])]:
        a.loc[a.q>pd.Period('2026Q3')-n,cols]=np.nan
    a=a[(a.quarter!=4)&(a.report.dt.year>=2012)].copy()
    a['cut']=pd.to_datetime(dict(year=a.report.dt.year,month=a.quarter.map({1:4,2:8,3:10}),day=1))+pd.offsets.MonthEnd(0)
    a['eligible']=(a.ORG_TYPE=='通用')&(a['asof']<=a.cut)&(a.equity>0)&(a.tt_core>0)&(a.tt_earn>0)&(a.tt_rev>0)
    return a

def reaction(d):
    cal=calendar().index;cl=array('close');m=array('market');ix=names().index.get_indexer(d.code);assert min(ix)>=0
    start=cal.searchsorted(d.notice);pre_trade=np.minimum(cal.searchsorted(d.cut,'right'),len(cal)-1)
    end=np.minimum(start+2,pre_trade);valid=(end>=start)&(start>0)&(start<len(cal))
    ans=np.full(len(d),np.nan);a=start[valid]-1;b=end[valid];j=ix[valid]
    base=cl[a,j];ans[valid]=cl[b,j]/np.where(base>0,base,np.nan)/(m[b]/m[a])-1
    return ans

def score(d):
    d=d.copy();d['ep']=d.tt_core/d.cap;d['cp']=d.tt_cf/d.cap;d['pe']=1/d.ep
    def meanrank(cols):
        return d.groupby('cut',sort=False)[cols].rank(pct=True).fillna(.5).mean(axis=1)
    d['G']=meanrank(['g_rev','t_rev','minr','t_core','core_inc']);d['Q']=meanrank(['roe','cfa','cash','dgm'])
    d['M']=meanrank(['mom','reaction']);d['V']=meanrank(['ep','cp'])
    d['growth']=.55*d.G+.30*d.Q+.15*d.M;d['garp']=.40*d.G+.25*d.Q+.10*d.M+.25*d.V
    d['screen']=(d.g_rev>0)&(d.g_core>0)&(d.t_rev>=.10)&(d.past4core>0)
    d['triple']=(d.y_rev>.4)&(d.y_earn>.4)&(d.y_core>.4)
    d['single']=(d.g_rev>.4)&(d.g_earn>.4)&(d.g_core>.4)
    d['low']=d.triple&(d.cap<2e10)&(d.V>.5)&(d.relhigh<.8)
    d['trend']=d.triple&(d.mom>0)&d.newhigh
    return d

def label_ends(z):
    # An issuer may still report OTC after disappearing from A shares. Count a missing
    # 60-session trailing market value at the outcome cutoff as a failure, not a deletion.
    cl=array('close');ix=names().index.get_indexer(z.code);cal=calendar().index
    for label,n in [('hit',4),('hit2',8),('delayed_hit',5)]:
        q=z.q+n;dt=pd.to_datetime(dict(year=q.dt.year+(q.dt.quarter==4).astype(int),month=q.dt.quarter.map({1:4,2:8,3:10,4:4}),day=1))+pd.offsets.MonthEnd(0)
        end=cal.searchsorted(dt,'right')-1;gone=(ix>=0)&(cl[end,ix]<=0)&(dt<=cal[-1])&z[label].notna()
        z.loc[gone,label]=0.
    return z

def build():
    a=financial(load());m=pd.read_parquet(ART/'market.parquet');d=m.merge(a,on=['cut','code'],how='left',validate='1:1')
    d['known']=d['asof']<=d.cut;d['pool']=d.live&d.eligible.eq(True);d['late_update']=d.updated>d.cut
    d['gone_pool']=d.pool&d.already_gone;d['gone_live']=d.live&d.already_gone;d['unknown_live']=d.live&~d.known
    audit=d.groupby('cut')[['live','gone_live','unknown_live','pool','gone_pool']].sum()
    z=label_ends(d[d.pool].copy().reset_index(drop=True));z['reaction']=reaction(z);z=score(z)
    audit=audit.join(z.groupby('cut')[['screen','triple','single','low','trend','late_update']].sum());export(audit.reset_index(),'筛选漏斗')
    assert (z.notice<=z.cut).all() and (z['asof']<=z.cut).all() and (z.bar>0).all() and z.cut.nunique()==45
    print(audit.iloc[::5]);print('total pool',len(z),'codes',z.code.nunique(),'update after cutoff',z.late_update.mean())
    z.to_parquet(ART/'panel.parquet',index=False);return z

if __name__=='__main__':build()
