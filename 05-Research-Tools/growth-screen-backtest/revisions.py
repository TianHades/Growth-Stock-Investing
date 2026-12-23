"""Optional manual-report audit and threshold-buffer diagnostic.

No company-level manually verified numbers are distributed with this public code.
To run the audit half, supply your own files under GSI_DATA_DIR/manual_audit/:

  original_audit.csv: code,report,group,status,rev,earn,core
      One row per sampled company-quarter. `report` is a date or a quarter label.
      `rev`, `earn`, `core` are cumulative amounts from the original disclosure;
      `group` is the previously assigned group and `status` your audit note.
  manual_overrides.csv (optional): code,report,page,rev,earn,core
      Hand-verified replacements. Each company-quarter must match exactly one row
      of original_audit.csv. `page` is the page in the source document.

Without original_audit.csv the audit is skipped; the threshold-buffer diagnostic
still runs from the compiled panel.
"""
import pandas as pd,numpy as np
from market import ART,OUT,DATA,export
from panel import load,financial,score
from validate import apr
from backtest import pick,CUTS,simulate,stats

AUDIT_DIR=DATA/'manual_audit'
AUDIT_FILE=AUDIT_DIR/'original_audit.csv'
OVERRIDE_FILE=AUDIT_DIR/'manual_overrides.csv'


def _quarter(value):
    text=str(value).strip()
    if 'Q' in text.upper():return pd.Period(text.upper(),freq='Q')
    return pd.Timestamp(text).to_period('Q')


def overrides():
    if not OVERRIDE_FILE.exists():return {}
    d=pd.read_csv(OVERRIDE_FILE,dtype={'code':str})
    needed={'code','report','page','rev','earn','core'}
    if not needed.issubset(d.columns):raise ValueError('manual_overrides.csv 缺列: '+str(sorted(needed-set(d.columns))))
    d['code']=d.code.str.zfill(6)
    return {(r.code,_quarter(r.report)):(int(r.page),float(r.rev),float(r.earn),float(r.core)) for r in d.itertuples()}


def _buffers(z):
    old=z[apr(z)];rows=[]
    for eps in [0,.01,.02,.05]:
        # Require a cushion (percentage points) on every growth test; this is a
        # local adverse perturbation, not a reconstruction of restated accounts.
        x=old[(old.t_rev>=.1+eps)&(old.t_rev<.5-eps)&(old.g_rev>old.last_rg+eps)&(old.g_rev>old.t_rev+eps)&(old.g_core>.25+eps)]
        w=[]
        for dt in CUTS:
            v=x[x.cut==dt];w.append(v.code.value_counts()/max(len(v),1))
        book=simulate(w,'buffer');p=x[x.cut>=CUTS[24]].groupby('cut')
        rows.append(dict(buffer=eps,n=p.size().mean(),hit=p.hit.mean().mean(),hit2=p.hit2.mean().mean(),**stats(book,24,45)))
    t=pd.DataFrame(rows);print(t[['buffer','n','hit','cagr','mdd']].round(4));export(t,'提速_阈值余量')


def _audit(z,a):
    r=pd.read_csv(AUDIT_FILE,dtype={'code':str})
    needed={'code','report','group','status','rev','earn','core'}
    if not needed.issubset(r.columns):raise ValueError('original_audit.csv 缺列: '+str(sorted(needed-set(r.columns))))
    r['code']=r.code.str.zfill(6);r['q']=r.report.map(_quarter)
    r['name']=r.code.map(z.drop_duplicates('code').set_index('code').name)
    for col in ['rev','earn','core']:r['original_'+col]=r[col]
    for (code,q),(page,*nums) in overrides().items():
        mask=(r.code==code)&(r.q==q)
        if mask.sum()!=1:raise ValueError('人工核实值须唯一匹配抽样表: %s %s'%(code,q))
        r.loc[mask,['original_rev','original_earn','original_core']]=nums;r.loc[mask,'manual_page']=page
        a.loc[(a.code==code)&(a.q==q),['rev','earn','core']]=nums
    for col in ['rev','earn','core']:r['err_'+col]=r[col]/r['original_'+col]-1
    r['max_relative']=r[['err_rev','err_earn','err_core']].abs().max(axis=1)
    b=financial(a).set_index(['code','q']);u=z.set_index(['code','q']);use=u.columns.intersection(b.columns);u[use]=b.reindex(u.index)[use]
    u=score(u.reset_index());u['apr']=apr(u);u['g40']=False
    for dt,g in u.groupby('cut'):u.loc[pick(g)['growth'],'g40']=True
    r=r.merge(u[['code','q','apr','g40']],on=['code','q'],validate='1:1');r['kept']=np.where(r.group=='APR',r.apr,np.where(r.group=='G40',r.g40,None))
    r.to_csv(OUT/'原稿差异核实.csv',index=False,encoding='utf-8-sig',float_format='%.10f')
    print(r.groupby('group').agg(n=('code','size'),exact=('max_relative',lambda x:(x==0).sum()),within_1pct=('max_relative',lambda x:(x<.01).sum()),kept=('kept','sum')))
    print(r[r.status!='three_values'][['code','group','max_relative','kept']])


def run():
    z=pd.read_parquet(ART/'panel.parquet');a=load()
    if AUDIT_FILE.exists():_audit(z,a)
    else:print('未提供 %s，跳过人工原稿核实；仍运行阈值余量诊断。'%AUDIT_FILE)
    _buffers(z)


if __name__=='__main__':run()
