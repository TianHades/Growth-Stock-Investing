"""Sina public historical daily candles. Use the locally installed AkShare format reader."""
import time,threading,concurrent.futures as cf,sys
import numpy as np,pandas as pd,requests,py_mini_racer
from akshare.stock.stock_zh_a_sina import hk_js_decode
from paths import DATA, DAILY

P=DAILY;P.mkdir(parents=True, exist_ok=True)
tls=threading.local()

def get(code):
    path=P/(code+'.parquet')
    if path.exists():return
    if not hasattr(tls,'s'):
        tls.s=requests.Session();tls.js=py_mini_racer.MiniRacer();tls.js.eval(hk_js_decode)
    sec=('sh' if code.startswith('6') else 'sz')+code
    for i in range(3):
        try:
            time.sleep(0.26 if not i else 1.6*i)
            r=tls.s.get(f'https://finance.sina.com.cn/realstock/company/{sec}/hisdata_klc2/klc_kl.js',timeout=14);r.raise_for_status()
            # Send only the encoded data string, never remote instructions, to the packaged parser.
            rows=tls.js.call('d',r.text.split('"')[1]);d=pd.DataFrame(rows).reindex(columns=['date','open','close','high','low','amount','prevclose'])
            d['date']=pd.to_datetime(d.date.str[:10]); d=d[d.date<='2026-12-18']
            assert len(d)>0 and d.date.is_monotonic_increasing and d.date.is_unique
            d.to_parquet(path.with_suffix('.tmp'),index=False);path.with_suffix('.tmp').replace(path);return
        except Exception as e:
            if i==2:print('NO_DATA',code,str(e)[:90],flush=True);return code

if __name__=='__main__':
    names=pd.read_json(DATA/'raw/industry.jsonl',lines=True,dtype={'code':str})
    codes=names.code.str.zfill(6).unique().tolist();np.random.default_rng(20261221).shuffle(codes)
    if len(sys.argv)>1:codes=sys.argv[1:]
    failed=[]
    with cf.ThreadPoolExecutor(6) as pool:
        for i,res in enumerate(pool.map(get,codes),1):
            if res:failed.append(res)
            if i%250==0:print(i,'of',len(codes),'unavailable',len(failed),flush=True)
    print('finished',len(codes),'unavailable',failed)
