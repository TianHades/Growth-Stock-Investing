"""Selection-adjusted diagnostic: compare the explored APR rule to a joint block-resampled family."""
import numpy as np,pandas as pd
from backtest import ENTRIES,CAL,SEED
from evidence import table
from market import export

def run():
    v=table('探索_净值',parse_dates=['date']).set_index('date');b=table('日净值',parse_dates=['date']).set_index('date')
    cols=['S','SP','SR','SPR','A','AP','AR','APR','A40','AP40','AR40','APR40','G_expensive','G_moderate','APR_cap100','APR_cap300','small_pos']
    base=['earn40','triple','single','low','trend','growth','garp','growth20','growth80','garp20','garp80','G','Q','V','M']
    n=v[cols+['pool','small']].join(b[base]);daily=np.log(n.loc[CAL[ENTRIES[24]-1]:]).diff().dropna();x=daily.groupby(daily.index.to_period('M')).sum()
    rows=[]
    for ctrl in ['pool','small']:
        rets=x[cols+base].sub(x[ctrl],axis=0);values=rets.to_numpy();r=values-values.mean(axis=0);sd=values.std(axis=0,ddof=1);N=len(x)
        for length in [3,6,12]:
            gen=np.random.default_rng(SEED);starts=gen.integers(0,N,size=(10000,(N+length-1)//length));index=((starts[:,:,None]+np.arange(length))%N).reshape(len(starts),-1)[:,:N]
            boot=np.concatenate([r[t].mean(axis=1) for t in np.array_split(index,25)])
            for key in ['APR','AP','A','growth']:
                j=rets.columns.get_loc(key);obs=values[:,j].mean();stat=obs/sd[j]
                rows.append([ctrl,key,N,length,len(sd),np.expm1(12*obs),(1+(boot[:,j]>=obs).sum())/10001,(1+((boot/sd).max(axis=1)>=stat).sum())/10001])
    out=pd.DataFrame(rows,columns=['base','strategy','months','block','family','relative_pa','p_single','p_family']);export(out,'多重试验诊断');print(out[out.strategy=='APR'].round(4).to_string(index=False))

if __name__=='__main__':run()
