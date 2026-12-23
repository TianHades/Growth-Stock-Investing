"""Exploration ONLY. All alternatives below were specified after examining the first test."""
import pandas as pd,numpy as np
from market import ART,OUT,export,names,calendar,array
from backtest import CUTS,CAL,ENTRIES,pick,match,simulate,stats,SEGS
from evidence import blocks,table

def alternatives(d):
    p=pick(d);base=d.screen;small=d.cap<2e10;pos=d.reaction>0
    step=(d.t_rev<.5)&(d.g_rev>d.t_rev)&(d.g_rev>d.last_rg)&(d.g_core>.25)
    rank=pd.concat([d.g_rev-d.last_rg,d.reaction,d.cash],axis=1).rank(pct=True).fillna(.5).mean(axis=1)
    r={'pool':d.index,'small':d.index[small],'small_pos':d.index[small&pos],'S':d.index[base],'SP':d.index[base&small],
       'SR':d.index[base&pos],'SPR':d.index[base&small&pos],'A':d.index[base&step],'AP':d.index[base&step&small],
       'AR':d.index[base&step&pos],'APR':d.index[base&step&pos&small]}
    for key in ('A','AP','AR','APR'):
        r[key+'40']=rank.loc[r[key]].nlargest(40).index
    g=d.loc[p['growth']];r['G40']=g.index;r['G_expensive']=g.index[g.pe>50];r['G_moderate']=g.index[(g.t_rev<1)&(g.t_core<2)&g.reaction.notna()]
    # Direct comparables for the expensive subgroup.
    rest=d[(d.pe>50)&~d.index.isin(g.index)];control=[]
    for ix in r['G_expensive']:
        dist=abs(np.log(rest.cap/g.at[ix,'cap']))+abs(np.log(rest.pe/g.at[ix,'pe']))+100*(rest.sector!=g.at[ix,'sector']);control.append(dist.idxmin())
    r['G_expensive_control']=pd.Index(control)
    for k in ['APR','A','AP','AR','SPR']:
        r[k+'_pair']=pd.Index(match(d,r[k],True)[0]);
    for h in [0,1]:r['APR_half'+str(h)]=r['APR'][d.loc[r['APR'],'code'].astype(int)%2==h]
    for cap in [1e10,3e10]:r['APR_cap'+str(int(cap/1e8))]=d.index[base&step&pos&(d.cap<cap)]
    return r

def run():
    z=pd.read_parquet(ART/'observations.parquet');weights={};rows=[];details=[];persist=[];seen=set()
    for dt,d in z.groupby('cut',sort=True):
        r=alternatives(d)
        for k,ix in r.items():
            g=d.loc[ix];n=len(g);div=40 if k in ['A40','AP40','AR40','APR40'] else max(1,n)
            weights.setdefault(k,[]).append(g.code.value_counts()/div)
            rows.append([dt,k,n,g.hit.mean(),g.hit2.mean(),g.delayed_hit.mean(),g.ret3.mean(),g.double.mean(),g.half.mean(),g.cap.median(),g.pe.median()])
            if k in ['APR','A','G_expensive']:details.append(g.assign(strategy=k))
        g=d.loc[r['G40']];repeat=g.code.isin(seen);seen.update(g.code)
        for tag,v in [('first',g[~repeat]),('repeat',g[repeat])]:persist.append([dt,tag,len(v),v.hit.mean(),v.hit2.mean(),v.ret3.mean()])
    export(pd.concat(details),'探索_入选明细');export(pd.DataFrame(persist,columns=['cut','type','n','hit','hit2','ret3']),'探索_首次与重复')
    c=pd.DataFrame(rows,columns=['cut','model','n','hit','hit2','delayed','ret3','double','half','cap','pe']);export(c,'探索_批次')
    book={};summary=[];tests=[]
    for k,w in weights.items():
        book[k]=simulate(w,'explore_'+k)
        if k in ('small','A','AP','AR','APR','SPR','pool'):
            book[k+'_delay']=simulate(w,'explore_'+k,delay=5);book[k+'_cost2']=simulate(w,'explore_'+k,multiple=2)
        if k=='APR':
            # Use a separate tag's daily contributions for a conservative, ex-post deletion test.
            from market import array as tape
            ix=names().index;op=tape('open');cl=tape('close');tot={}
            for j in range(24,len(CUTS)):
                w0=w[j];cols=ix.get_indexer(w0.index);s=ENTRIES[j];e=ENTRIES[j+1] if j+1<len(CUTS) else -1
                initial=op[s,cols];end=op[e,cols] if e!=-1 else cl[-1,cols];r=end/np.where(initial>0,initial,np.nan)-1
                for code,val in (w0*r).dropna().items():tot[code]=tot.get(code,0.)+val
            winners=pd.Series(tot).sort_values(ascending=False);export(winners.rename('contrib').rename_axis('code').reset_index(),'探索_APR贡献近似')
            for n in [1,5,10]:book[k+'_omit'+str(n)]=simulate(w,'explore_'+k,blacklist=winners.index[:n])
    nav=pd.DataFrame({k:v.nav for k,v in book.items()});export(nav.reset_index(),'探索_净值')
    for k,x in book.items():
        for seg,(lo,hi) in SEGS.items():
            row=dict(segment=seg,model=k,**stats(x,lo,hi));g=c[(c.model==k)&c.cut.isin(CUTS[lo:hi])]
            if len(g):
                row.update(nmin=g.n.min(),nmean=g.n.mean(),nmax=g.n.max());
                for name,h in [('hit',12),('hit2',24),('ret3',12),('double',12),('half',12),('delayed',16)]:
                    row[name]=g.loc[(g.cut+pd.DateOffset(months=h)<CAL[ENTRIES[hi]]) if hi<len(CUTS) else g.cut.notna(),name].mean()
            summary.append(row)
    a=pd.DataFrame(summary);export(a,'探索_完整结果');print(a[a.segment=='留出'][['model','cagr','mdd','cash','hit','hit2','nmean','double','half']].round(4).to_string(index=False))
    d=np.log(nav.loc[CAL[ENTRIES[24]-1]:]).diff().dropna();m=d.groupby(d.index.to_period('M')).sum()
    for k in ['A','AP','AR','APR','SPR']:
        for base in ['pool','small',k+'_pair']:
            x=m[k]-m[base];lo,hi=blocks(x,6);t=d[k]-d[base];ys=t.groupby(t.index.year).sum();omit=min((t.sum()-v)*242/(len(t)-(t.index.year==j).sum()) for j,v in ys.items())
            tests.append([k,base,np.expm1(x.mean()*12),np.expm1(lo*12),np.expm1(hi*12),int((ys>0).sum()),np.expm1(omit)])
    out=pd.DataFrame(tests,columns=['model','base','ann_relative','boot_lo','boot_hi','win_years','worst_delete_year']);export(out,'探索_收益区间');print(out.round(4).to_string(index=False))
    print(a[a.model.isin(['pool','small','A','AP','AR','APR','SPR','G40'])].pivot(index='model',columns='segment',values='cagr').round(4))

if __name__=='__main__':run()
