"""Do signals work sooner? New panel at the earliest complete post-notice close, not month-end survivors."""
import pandas as pd,numpy as np
from market import ART,OUT,export,names,calendar,array
from panel import load,financial,label_ends
from evidence import blocks

def run():
    cal=calendar().index;codes=names().index;meta=pd.read_parquet(ART/'meta.parquet').set_index('code').loc[codes];a=label_ends(financial(load()))
    a=a[a.eligible&a.code.isin(codes)].copy();a['j']=codes.get_indexer(a.code);a['t']=cal.searchsorted(a['asof'],'right');a=a[a.t<len(cal)-1]
    cl=array('close');op=array('open');amt=array('amount');bar=array('raw');flags=array('flags');m=array('market')
    sh=pd.read_parquet(ART/'shares.parquet').sort_values('day');si=codes.get_indexer(sh.code);sd=sh.day.to_numpy();ss=sh.shares.to_numpy();ipo=meta.ipo.to_numpy()
    shares=np.zeros(len(codes));last=0;parts=[]
    # Precompute 20-session liquidity gates only at event dates. Controls use the nearest 20 other issuers by size.
    for t,g in a.groupby('t'):
        end=sd.searchsorted(cal[t].to_datetime64(),'right')
        for p in range(last,end):
            if si[p]>=0:shares[si[p]]=ss[p]
        last=end;cap=shares*bar[t];active=(ipo<=(cal[t]-pd.DateOffset(years=2)).to_datetime64())&(bar[t]>0)&(cap>=2.e9)
        active&=((amt[t-19:t+1]>0).sum(axis=0)>=15)&(np.median(amt[t-19:t+1],axis=0)>=2.e7)
        g=g.loc[active[g.j]].copy()
        if not len(g):continue
        ix=np.flatnonzero(active);ix=ix[np.argsort(cap[ix])];j=g.j.to_numpy();ranks=np.empty(len(codes),int);ranks[ix]=np.arange(len(ix));r=ranks[j]
        start=np.clip(r-10,0,len(ix)-21);p=start[:,None]+np.arange(21);peers=ix[p[p!=r[:,None]].reshape(-1,20)]
        g['cap']=cap[j];g['signal']=cal[t];g['entry']=cal[t+1];g['reaction']=cl[t,j]/np.where(cl[t-1,j]>0,cl[t-1,j],np.nan)/(m[t]/m[t-1])-1
        g['skip']=~np.isin(flags[t+1,j],[1,3]);g['days_after']=(g.signal-g.notice).dt.days
        for h in [20,60]:
            if t+1+h>=len(cal):continue
            initial=op[t+1];final=op[t+1+h];ok=np.isin(flags[t+1],[1,3]);ret=np.where(ok,final/np.where(initial>0,initial,np.nan)*(.997/1.002)-1,0.)
            g['r'+str(h)]=ret[j];g['ex'+str(h)]=ret[j]-ret[peers].mean(axis=1)
        parts.append(g)
    z=pd.concat(parts,ignore_index=True);z['pos']=z.reaction>0;z['small']=z.cap<2e10
    z['triple']=(z.y_rev>.4)&(z.y_earn>.4)&(z.y_core>.4);z['single']=(z.g_rev>.4)&(z.g_earn>.4)&(z.g_core>.4)
    z['S']=(z.g_rev>0)&(z.g_core>0)&(z.t_rev>=.10)&(z.past4core>0)
    z['A']=z.S&(z.t_rev<.5)&(z.g_rev>z.t_rev)&(z.g_rev>z.last_rg)&(z.g_core>.25);z['AP']=z.A&z.small
    z['pool']=True;z['early']=(z.signal<z.cut-pd.Timedelta(days=7));z.to_parquet(ART/'events.parquet',index=False)
    rows=[];summary=[]
    for signal in ['pool','triple','single','S','A','AP']:
        for cond,mask in [('all',z.pool),('positive',z.pos),('nonpos',z.reaction<=0),('positive_early',z.pos&z.early)]:
            d=z[z[signal]&mask];b=d.groupby('cut').agg(n=('code','size'),r20=('r20','mean'),r60=('r60','mean'),ex20=('ex20','mean'),ex60=('ex60','mean'),hit=('hit','mean'),hit2=('hit2','mean'),skip=('skip','mean'))
            b.loc[b.index>'2026-04-30',['r60','ex60']]=np.nan;b.loc[b.index>'2026-08-31',['r20','ex20']]=np.nan
            rows.append(b.reset_index().assign(model=signal,cond=cond))
            for stage,which in [('前段',b.index<'2020-04-01'),('后段',b.index>='2020-04-01')]:
                g=b.loc[which];out=dict(model=signal,cond=cond,stage=stage,n=g.n.sum(),**g.drop(columns='n').mean().to_dict())
                for h in ['ex20','ex60']:
                    y=g[h].dropna();lo,hi=blocks(y,3);out.update({h+'_lo':lo,h+'_hi':hi,h+'_periods':len(y),h+'_wins':int((y>0).sum())})
                summary.append(out)
    a=pd.DataFrame(summary);export(a,'公告日_事件结果');export(pd.concat(rows),'公告日_分期');print('events',len(z));print(a[(a.stage=='后段')&(a.cond!='positive_early')][['model','cond','n','hit','ex20','ex20_lo','ex20_hi','ex60','ex60_lo','ex60_hi','ex60_wins']].round(4).to_string(index=False))

if __name__=='__main__':run()
