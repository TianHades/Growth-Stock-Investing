"""Period-weighted discovery tests, dependence-aware diagnostics and implementation sheet."""
import numpy as np,pandas as pd
from market import ART,OUT,export,calendar,names,array,ROOT
from backtest import CUTS,ENTRIES,SEGS,CAL,SEED,pick

def table(name,**kw):return pd.read_csv(OUT/(name+'.csv'),encoding='utf-8-sig',**kw)

def blocks(x,L,seed=SEED):
    x=np.array(x,dtype=float);n=len(x);rng=np.random.default_rng(seed)
    if n<L:return np.nan,np.nan
    starts=rng.integers(0,n,size=(10000,(n+L-1)//L));ix=((starts[:,:,None]+np.arange(L))%n).reshape(len(starts),-1)[:,:n]
    return np.quantile(x[ix].mean(axis=1),[.025,.975])

def compare(coh):
    summary=[];cmp=[]
    for segment,(lo,hi) in SEGS.items():
        frame=coh[coh.cut.isin(CUTS[lo:hi])];end=CAL[ENTRIES[hi]] if hi<len(CUTS) else CAL[-1]
        for model,g in frame.groupby('model'):
            r={'segment':segment,'model':model,'n_avg':g.n.mean(),'n_min':g.n.min(),'n_max':g.n.max(),'hits_n':int((g.hit*g.n).sum().round()) if hi==45 else np.nan,
               'n_valid':int(g.loc[g.hit.notna(),'n'].sum()) if hi==45 else np.nan}
            for col in ['hit','hit2','delayed_hit','double','half','ret3','ret3_med','ret6','f_rev_med','f_core_med','miss_fin','sectors','topsector','pe_med','cap_med','blocked','already_gone']:
                horizon={'hit':12,'hit2':24,'delayed_hit':16,'ret3':12,'ret3_med':12,'ret6':24,'double':12,'half':12,'f_rev_med':12,'f_core_med':12,'miss_fin':12}.get(col,0)
                use=(g.cut+pd.DateOffset(months=horizon)<end) if hi<45 else g.cut.notna()
                r[col]=g.loc[use,col].mean()
            summary.append(r)
        for col,L,h in [('hit',3,12),('hit2',6,24),('delayed_hit',4,16),('double',3,12),('half',3,12),('ret3',3,12)]:
            p=frame.pivot(index='cut',columns='model',values=col)
            if hi<45:p=p.loc[p.index+pd.DateOffset(months=h)<end]
            for model in ['growth','garp','triple','single','G','Q','V','M','screen','trend','low']:
                bases=['pool']+([model+'_pair',model+'_style','triple','screen'] if model in ('growth','garp') else [])
                for base in bases:
                    gap=(p[model]-p[base]).dropna();lower,upper=blocks(gap,L)
                    cmp.append([segment,col,model,base,len(gap),(gap>0).sum(),gap.mean(),gap.median(),gap.min(),lower,upper])
    a=pd.DataFrame(summary);b=pd.DataFrame(cmp,columns=['segment','metric','model','base','periods','wins','mean_diff','median_diff','worst_diff','boot_low','boot_high'])
    export(a,'发现率汇总');export(b,'批次差异与区间');return a,b

def returns_check():
    nav=table('日净值',parse_dates=['date']).set_index('date');m=nav.loc[CAL[ENTRIES[24]-1]:];diff=np.log(m).diff().iloc[1:]
    logs=diff.groupby(diff.index.to_period('M')).sum();rows=[]
    for col in ['growth','garp','triple','G','Q','M','V']:
        for base in ['pool','hs300']+([col+'_pair',col+'_style'] if col in ('growth','garp') else []):
            x=logs[col]-logs[base];lo,hi=blocks(x,6)
            exc=diff[col]-diff[base];yrs=exc.groupby(exc.index.year).sum()
            leave=[np.expm1((exc.sum()-v)*242/(len(exc)-(exc.index.year==y).sum())) for y,v in yrs.items()]
            rows.append([col,base,len(x),int((x>0).sum()),np.expm1(x.mean()*12),np.expm1(lo*12),np.expm1(hi*12),yrs.idxmax(),min(leave),max(leave)])
    out=pd.DataFrame(rows,columns=['model','base','months','positive_months','relative_pa','boot_low','boot_high','best_year','worst_leave_year_out','best_leave_year_out']);export(out,'留出收益敏感性')
    return out

def candidates(z):
    # Current names only for readability; selected based on financial and price fields alone.
    d=z[z.cut==max(CUTS)].copy();x=pick(d)
    for key,title in [('growth','成长排名'),('garp','价格约束排名')]:
        d[title]=pd.Series(np.arange(1,len(x[key])+1),index=x[key])
    d=d[d.index.isin(np.union1d(x['growth'],x['garp']))].sort_values('成长排名');d['cap']/=1e8
    d['diagnosis']=d.apply(lambda r:'；'.join([s for cond,s in [(r.cash<.6,'现金转化低'),(r.ar_growth-r.t_rev>.2,'应收快于收入'),(r.inv_growth-r.t_rev>.2,'库存快于收入'),(r.dgm<-.03,'毛利率回落'),(r.purity<.7,'扣非占比低'),(r.pe>60,'估值敏感'),(r.g_core>3,'检查基数/并表'),(r.reaction<0,'公告反应负')] if cond]) or '仍需核合同及估值',axis=1)
    cols={'code':'代码','name':'资料简称','sector':'参考行业','notice':'三表公告日','成长排名':'成长排名','价格约束排名':'价格约束排名','growth':'成长分','garp':'价格约束分','cap':'月末总市值亿','pe':'滚动扣非PE','g_rev':'单季营收同比','g_core':'单季扣非同比','t_rev':'滚动营收同比','t_core':'滚动扣非同比','minr':'最弱季度营收同比','roe':'扣非ROE','cash':'经营现金流除归母','dgm':'毛利率变化','mom':'半年收益','reaction':'公告窗口相对市场','triple':'累计三项超40','diagnosis':'需查证非剔除'}
    export(d[list(cols)].rename(columns=cols),'20261031历史信号_非当前推荐')

def diagnostic(z):
    y=z[z.cut>=CUTS[24]].copy();items=[]
    for dt,d in y.groupby('cut'):
        p=pick(d)
        for model in ('growth','garp','triple','screen','pool'):
            sub=d.loc[p[model]]
            for f,v in [('估值',sub.pe),('质量',sub.Q),('反馈',sub.reaction),('连续性',sub.minr),('现金流',sub.cash),('体量',sub.cap),('累计三高',sub.triple.astype(float))]:
                if f=='估值':part=pd.cut(v,[-np.inf,25,50,np.inf],labels=['≤25','25到50','>50'])
                elif f=='体量':part=pd.cut(v,[-np.inf,2e10,np.inf],labels=['≤200亿','>200亿'])
                else:
                    th={'质量':.6,'反馈':0,'连续性':.1,'现金流':.8,'累计三高':.5}[f];part=pd.cut(v,[-np.inf,th,np.inf],labels=['低','高'])
                for name,b in sub.groupby(part,observed=True):
                    items.append([dt,model,f,name,len(b),b.hit.mean(),b.hit2.mean(),b.ret3.mean(),b.double.mean(),b.half.mean()])
    parts=pd.DataFrame(items,columns=['cut','model','feature','bucket','n','hit','hit2','ret3','double','half'])
    export(parts.groupby(['model','feature','bucket']).agg(periods=('cut','size'),avg_n=('n','mean'),hit=('hit','mean'),hit2=('hit2','mean'),ret3=('ret3','mean'),double=('double','mean'),half=('half','mean')).reset_index(),'探索性拆分')

def first_signals(z):
    a=[];z=z.sort_values(['cut','code']);
    for model in ['growth','garp','triple','screen','pool']:
        seen=set();ids=[]
        for dt,g in z.groupby('cut'):
            ii=pick(g)[model];p=g.loc[ii];new=p[~p.code.isin(seen)];seen.update(p.code)
            if dt>=CUTS[24]:ids.extend(new.index)
        sub=z.loc[ids];rows=sub.groupby('cut').agg(n=('code','size'),hit=('hit','mean'),hit2=('hit2','mean'),ret3=('ret3','mean'),double=('double','mean')).reset_index();rows['model']=model;a.append(rows)
    export(pd.concat(a),'首次入选')

def main():
    z=pd.read_parquet(ART/'observations.parquet');coh=table('批次检验',parse_dates=['cut']);s,b=compare(coh);r=returns_check();candidates(z);diagnostic(z);first_signals(z)
    print(s[(s.segment=='留出')&s.model.isin(['pool','growth','garp','triple','screen'])].round(4).T.to_string());print(b[(b.segment=='留出')&(b.metric=='hit')&b.model.isin(['growth','garp'])].round(4).to_string(index=False));print(r.head(8).round(4).to_string(index=False))

if __name__=='__main__':main()
