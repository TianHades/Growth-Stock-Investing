"""Download Eastmoney statement snapshots, including formerly listed companies."""
import concurrent.futures as cf
import time, requests, threading, sys
import pandas as pd
from paths import DATA

CACHE=DATA
CACHE.mkdir(parents=True, exist_ok=True)
URL='https://datacenter.eastmoney.com/api/data/v1/get'
FIELDS={'GINCOME': 'ORG_TYPE,TOTAL_OPERATE_INCOME,OPERATE_COST,PARENT_NETPROFIT,DEDUCT_PARENT_NETPROFIT,OPERATE_PROFIT,INVEST_INCOME',
        'GBALANCE':'SHARE_CAPITAL,TOTAL_ASSETS,TOTAL_PARENT_EQUITY,TOTAL_LIABILITIES,ACCOUNTS_RECE,INVENTORY,CONTRACT_LIAB,FIXED_ASSET',
        'GCASHFLOW':'NETCASH_OPERATE,CONSTRUCT_LONG_ASSET,SALES_SERVICES'}
tls=threading.local()

def page(table,dt,num):
    if not hasattr(tls,'s'): tls.s=requests.Session()
    p=dict(reportName='RPT_F10_FINANCE_'+table,columns='SECUCODE,REPORT_DATE,NOTICE_DATE,UPDATE_DATE,'+FIELDS[table],pageSize=500,pageNumber=num,
           filter=f'''(REPORT_DATE='{dt}')(SECURITY_TYPE_CODE="058001001")''',sortColumns='SECUCODE',sortTypes='1')
    for i in range(5):
        time.sleep(0.19 if i==0 else 1.8**i)
        try:
            r=tls.s.get(URL,params=p,timeout=24); r.raise_for_status(); j=r.json()
            if not j.get('result'): raise ValueError(j.get('message'))
            return j['result']
        except Exception:
            if i==4:raise

def quarter(task):
    table,dt=task
    path=CACHE/f'{table}_{dt}.parquet'
    if path.exists(): return
    try:
        a=page(table,dt,1); parts=a['data']
        for i in range(2,a['pages']+1):parts.extend(page(table,dt,i)['data'])
        d=pd.DataFrame(parts)
        assert len(d)==a['count'] and d.SECUCODE.is_unique and d.REPORT_DATE.str.startswith(dt).all(), (len(d),a['count'],d.SECUCODE.nunique())
        d=d[d.SECUCODE.str.match(r'^(00|30|60|68)\d{4}\.(SH|SZ)$')]
        d.to_parquet(path.with_suffix('.tmp'),index=False);path.with_suffix('.tmp').replace(path)
        print(table,dt,len(d),flush=True)
    except Exception as e:
        print('ERROR',table,dt,str(e)[:150],flush=True);return task

if __name__=='__main__':
    periods=list(pd.period_range('2007Q1','2026Q3',freq='Q'))
    jobs=[(t,str(q.end_time.date())) for t in (sys.argv[1:] or FIELDS) for q in periods]
    with cf.ThreadPoolExecutor(4) as pool: failed=[x for x in pool.map(quarter,jobs) if x]
    if failed:print('incomplete:',failed);sys.exit(1)
