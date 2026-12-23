"""Robustness, independent rounded-lot implementation, and user-facing signal export."""
import numpy as np,pandas as pd
from market import ART,OUT,export,names,calendar,array
from backtest import CUTS,CAL,ENTRIES,simulate,stats,SEGS,pick,match
from evidence import table,blocks

def apr(z):
    return z.screen&(z.t_rev<.5)&(z.g_rev>z.t_rev)&(z.g_rev>z.last_rg)&(z.g_core>.25)&(z.cap<2e10)&(z.reaction>0)

def sensitivity(z):
    cl=array('close');market=array('market');ix=names().index.get_indexer(z.code)
    start=CAL.searchsorted(z.notice,'right');stop=CAL.searchsorted(z.cut,'right')-1
    ok=(start+2<=stop);ret=cl[start+2,ix]/np.where(cl[start-1,ix]>0,cl[start-1,ix],np.nan)/(market[start+2]/market[start-1])-1
    full=pd.Series((ret>0)&ok,index=z.index);pos=z.reaction>0;small=z.cap<2e10;s=z.screen&pos&small
    a=(z.t_rev<.5)&(z.g_rev>z.t_rev)&(z.g_rev>z.last_rg)&(z.g_core>.25)
    spec={'APR':s&a,'subsequent3':z.screen&small&a&full,'full_window':s&a&ok,'liquid50m':s&a&(z.liq>=5e7),
          'no_star':s&a&~z.code.str.startswith('68'),'mainboard':s&a&~z.code.str.startswith(('30','68')),
          'positive_ocf':s&a&(z.tt_cf>0),'exclude_2020_lowbase':s&a&~((z.g_core>5)|(z.g_rev>1.5)),
          'no_financial_lev':s&a&(z.liab/z.assets<.7),'higher_floor':s&a&(z.cap>=5e9),
          'remove_acceleration':s&~a,'growth20':s&(z.t_rev<.5)&(z.g_rev>z.t_rev)&(z.g_rev>z.last_rg)&(z.g_core>.20),
          'growth30':s&a&(z.g_core>.30),'rev40':s&a&(z.t_rev<.40),
          'rev60':s&(z.t_rev<.60)&(z.g_rev>z.t_rev)&(z.g_rev>z.last_rg)&(z.g_core>.25),
          'gap5':s&a&(z.g_rev-z.last_rg>.05),'only_yoy_up':s&(z.t_rev<.5)&(z.g_rev>z.last_rg)&(z.g_core>.25)}
    rows=[];pairrows=[]
    for k,mask in spec.items():
        d=z[mask];w=[g.code.value_counts()/max(1,len(g)) for g in [d[d.cut==t] for t in CUTS]]
        x=simulate(w,k);g=d[d.cut>=CUTS[24]].groupby('cut');r=dict(name=k,n=g.size().mean(),hit=g.hit.mean().mean(),hit2=g.hit2.mean().mean())
        for seg,(lo,hi) in SEGS.items():
            v=stats(x,lo,hi);r['ret_'+seg]=v['cagr'];r['dd_'+seg]=v['mdd']
        rows.append(r)
        if k=='APR':
            export(x.reset_index(),'提速_执行日表')
            for t,e in z.groupby('cut'):
                p=e[mask.loc[e.index]];idx,same=match(e,p.index,True);c=e.loc[idx]
                for left,right,sc in zip(p.itertuples(),c.itertuples(),same):pairrows.append([t,left.code,right.code,sc,left.cap,right.cap,left.V,right.V,left.M,right.M])
            export(pd.DataFrame(pairrows,columns=['cut','code','peer','same_sector','cap','peer_cap','V','peer_V','M','peer_M']),'提速_匹配对照')
    q=pd.DataFrame(rows);export(q,'提速_参数敏感性');print(q[['name','n','hit','hit2','ret_早段','ret_隔离','ret_留出','dd_留出']].round(4).to_string(index=False))

def lots(z,capital):
    # Independent cash book: liquidate all on each decision, including continuations,
    # re-buy in whole lots and cap each buy at 0.1% of pre-decision turnover. Suspensions
    # and locked lower limits wait for a sellable open. Dividend reinvestment is approximated.
    d=z[apr(z)&(z.cut>=CUTS[24])];codes=names().index;op=array('open');cl=array('close');flag=array('flags');raw=array('raw')
    due=dict(zip(ENTRIES[24:],CUTS[24:]));lotsize=np.where(codes.str.startswith('68'),200,100);cash=float(capital);held={};pending=set();log=[];miss=0;fills=0
    for t in range(ENTRIES[24],len(CAL)):
        if t in due:pending=set(held)
        for j in list(pending):
            if flag[t,j] in (1,2):
                gross=held.pop(j)*op[t,j];cash+=gross*.997-max(0,5-gross*.00025);pending.remove(j)
        if t in due:
            g=d[d.cut==due[t]];budget=cash/len(g)
            for rec in g.itertuples():
                j=codes.get_loc(rec.code)
                if j in held or flag[t,j] not in (1,3):miss+=1;continue
                # raw close / adjusted close recovers only today's split scale, not today's return.
                scale=float(cl[t,j])/raw[t,j];grosslot=lotsize[j]*op[t,j]/scale
                count=int((min(budget,rec.liq*.001)-5)/(grosslot*1.002));v=count*grosslot
                if count<1:miss+=1;continue
                cash-=v*1.002+max(0,5-v*.00025);held[j]=count*lotsize[j]/scale;fills+=1
        assert cash>=-.001
        nav=(cash+sum(units*cl[t,j] for j,units in held.items()))/capital
        log.append((CAL[t],nav,cash/(capital*nav),len(held)))
    book=pd.DataFrame(log,columns=['date','nav','cash','positions']).set_index('date');summary=stats(book,24,45)
    return dict(capital=capital,filled=fills,missed=miss,cash=book.cash.mean(),n=book.positions.mean(),**summary)

def publish(z):
    z=z.copy();z['APR']=apr(z);z['entry']=z.cut.map(dict(zip(CUTS,CAL[ENTRIES])));z['gap']=z.g_rev-z.last_rg
    z['G40']=False;z['rankG']=z[z.screen].groupby('cut').growth.rank(method='first',ascending=False);z.loc[z.rankG<=40,'G40']=True
    z['cap_100m']=z.cap/1e8;z['liq_10k']=z.liq/1e4;z['trigger']=z.apply(lambda x:'双入选' if x.APR and x.G40 else ('提速' if x.APR else '成长'),axis=1)
    # Security identities are reported as stored. Historical ticker changes are an
    # input-data reconciliation issue in the public version, not code-level overrides.
    z['report_code']=z.code
    z['name']=z.name.fillna(z.code.map(names().name));f=pd.read_parquet(ART/'display.parquet').set_index('code').industry
    z.loc[z.sector=='未分类','sector']=z.code.map(f).fillna('未分类')
    z['base_positive']=z.past4core>0
    v=z[z.cut==CUTS[-1]].sort_values(['APR','G40','report_code'],ascending=[False,False,True])
    v[['report_code','name','cap_100m','t_rev','g_rev','last_rg','g_core','base_positive','reaction','APR','G40','single','growth','rankG','sector','pe']].to_csv(OUT/'当期盈利池.csv',index=False,encoding='utf-8-sig',float_format='%.15g')
    from scan import FIELDS
    demo=v[['cut','report_code','name','asof','cap_100m','base_positive','g_rev','last_rg','g_earn','g_core','t_rev','t_core','minr','core_inc','roe','cfa','cash','dgm','mom','reaction']].copy()
    demo['base_positive']=demo.base_positive.astype(int);demo.columns=FIELDS
    demo.to_csv(OUT/'复筛输入示例.csv',index=False,encoding='utf-8-sig',float_format='%.17g')
    z=z[z.APR|z.G40].copy();z['risk']=z.apply(lambda r:'；'.join([s for cond,s in [(r.cash<.6,'收现偏弱'),(r.ar_growth-r.t_rev>.2,'应收增长快'),(r.inv_growth-r.t_rev>.2,'库存增长快'),(r.dgm<-.03,'毛利率回落'),(r.purity<.7,'扣非占比低'),(r.pe>60,'高估值'),(r.g_core>3,'排查低基数'),(r.reaction<0,'公告反应负')] if cond]) or '核验订单与估值',axis=1)
    zh={'cut':'信号日','entry':'模拟调仓日','report_code':'当期代码','name':'参考简称','sector':'行业参考','trigger':'名单','notice':'公告日','cap_100m':'总市值亿','liq_10k':'成交额中位万','g_rev':'本季收入同比','last_rg':'前季收入同比','gap':'同比提速幅度','t_rev':'TTM收入同比','g_core':'本季扣非同比','t_core':'TTM扣非同比','reaction':'公告相对反应','pe':'扣非PE','cash':'经营现金流除归母','roe':'扣非ROE','dgm':'毛利率变化','minr':'最弱季收入同比','rankG':'成长排序','risk':'复核提示','blocked':'模拟未买入','f_rev':'后四季收入增速','f_core':'后四季扣非增速','hit':'一年兑现','hit2':'两年兑现','ret3':'一年估值日回报'}
    z['both']=z.APR&z.G40;z=z.sort_values(['cut','both','APR','report_code'],ascending=[True,False,False,True]);export(z[list(zh)].rename(columns=zh),'成长与提速_历史明细')
    last=z[z.cut==CUTS[-1]];export(last[list(zh)[:-6]].rename(columns=zh),'两张研究名单_20261031')
    a=table('探索_批次',parse_dates=['cut']);b=table('批次检验',parse_dates=['cut']);c=a[a.model.isin(['APR','AP','small','APR_pair','pool'])].rename(columns={'delayed':'delayed_hit'});c=pd.concat([c,b[b.model.isin(['growth','growth_pair','triple','single'])]],ignore_index=True)
    reports=[]
    for h,L in [('hit',3),('hit2',6),('delayed_hit',4),('ret3',3)]:
        p=c[c.cut>=CUTS[24]].pivot(index='cut',columns='model',values=h)
        for m in ['pool','small','APR_pair','triple','single']:
            v=(p.APR-p[m]).dropna();lo,hi=blocks(v,L);reports.append([h,m,len(v),(v>0).sum(),v.mean(),lo,hi])
    export(pd.DataFrame(reports,columns=['metric','base','periods','wins','mean_diff','boot_lo','boot_hi']),'提速_兑现区间')
    x=table('探索_净值',parse_dates=['date']).set_index('date')[['APR','AP','small','pool','APR_pair']]
    y=table('日净值',parse_dates=['date']).set_index('date')[['growth','triple','single','hs300']];nav=x.join(y)
    r=nav.pct_change().fillna(nav.iloc[0]-1);export(((1+r).groupby(r.index.year).prod()-1).rename_axis('year').reset_index(),'主要规则逐年')
    p=c.pivot(index='cut',columns='model',values='hit');p['n_APR']=c[c.model=='APR'].set_index('cut').n;p['n_pool']=c[c.model=='pool'].set_index('cut').n
    p['APR_hit2']=c[c.model=='APR'].set_index('cut').hit2;p['growth_hit2']=c[c.model=='growth'].set_index('cut').hit2
    for k in ['APR','pool','small','growth','hs300']:
        p[k+'_ret']=[stats(nav[[k]].rename(columns={k:'nav'}),i,i+1)['total'] for i in range(45)]
    export(p.reset_index(),'主要规则分期')

def run():
    z=pd.read_parquet(ART/'observations.parquet');sensitivity(z);a=pd.DataFrame([lots(z,c) for c in [300000,1000000,3000000,10000000]]);export(a,'提速_整手压力');print(a.round(4).to_string(index=False));publish(z)

if __name__=='__main__':run()
