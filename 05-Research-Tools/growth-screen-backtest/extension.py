"""Secondary lockbox: low liquidity and smaller cap observations disjoint from primary stock-date rows."""
import numpy as np,pandas as pd
from market import ART,export
from panel import load,financial,reaction,label_ends,score
from backtest import simulate,stats,CUTS,SEGS
from evidence import blocks
from validate import apr

def run():
    m=pd.read_parquet(ART/'market.parquet');b=m.age2&(m.days20>=15)&(m.bar>0)
    a=financial(load());z0=pd.read_parquet(ART/'panel.parquet',columns=['code','cut']);summary=[];rows=[]
    for tag,ok in [('liq10_20',(m.cap>=2e9)&(m.cap<2e10)&(m.liq>=1e7)&(m.liq<2e7)),('cap10_20',(m.cap>=1e9)&(m.cap<2e9)&(m.liq>=2e7))]:
        d=m[b&ok].merge(a[a.eligible],on=['code','cut'],validate='1:1');assert not d.live.any() and not len(d.merge(z0,on=['cut','code']))
        d=label_ends(d);d['reaction']=reaction(d);d=score(d);d['sel']=apr(d);print(tag,len(d),d.sel.sum())
        for group in ('base','selected','cap5pct'):
            x=d if group=='base' else d[d.sel];w=[]
            for dt in CUTS:
                s=x[x.cut==dt];w.append(s.code.value_counts()/max(20 if group=='cap5pct' else 1,len(s)))
                rows.append(dict(tag=tag,group=group,cut=dt,n=len(s),hit=s.hit.mean(),hit2=s.hit2.mean(),delayed=s.delayed_hit.mean()))
            book=simulate(w,tag+group);stress=simulate(w,tag+group,multiple=2)
            for stage,(lo,hi) in SEGS.items():
                if stage not in ('全程','留出'):continue
                r=pd.DataFrame(rows);g=r[(r.tag==tag)&(r.group==group)&r.cut.isin(CUTS[lo:hi])].set_index('cut');ctrl=r[(r.tag==tag)&(r.group=='base')].set_index('cut');diff=(g.hit-ctrl.hit).dropna();low,high=blocks(diff,3)
                summary.append(dict(tag=tag,group=group,segment=stage,n=g.n.mean(),nmin=g.n.min(),valid=len(diff),wins=int((diff>0).sum()),hit=g.hit.mean(),hit2=g.hit2.mean(),diff=diff.mean(),low=low,high=high,stress=stats(stress,lo,hi)['cagr'],**stats(book,lo,hi)))
    out=pd.DataFrame(summary);export(out,'外推_未用股票时点');export(pd.DataFrame(rows),'外推_分期');print(out[['tag','group','segment','n','nmin','valid','wins','hit','hit2','diff','low','high','cagr','stress','cash','mdd']].round(4).to_string(index=False))

if __name__=='__main__':run()
