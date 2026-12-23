"""Corporate-action adjustments. In particular, actions DURING trading halts."""
import concurrent.futures as cf,json,threading,time,sys
import requests,pandas as pd,numpy as np
from paths import DATA, FACTORS

F=FACTORS;F.mkdir(parents=True, exist_ok=True)
tls=threading.local()

def get(code):
    p=F/(code+'.json')
    if p.exists():return
    sym=('sh' if code.startswith('6') else 'sz')+code
    if not hasattr(tls,'s'):tls.s=requests.Session()
    for n in range(3):
        try:
            time.sleep(0.39 if n==0 else 2*n)
            text=tls.s.get('https://finance.sina.com.cn/realstock/company/'+sym+'/hfq.js',timeout=10).content.decode('ascii','ignore')
            obj=json.JSONDecoder().raw_decode(text.split('=',1)[1].strip())[0];v=obj['data']
            assert len(v) and all(float(x['f'])>0 for x in v)
            p.write_text(json.dumps(v),encoding='utf8');return
        except Exception as e:
            if n==2:return code

if __name__=='__main__':
    codes=pd.read_json(DATA/'raw/industry.jsonl',lines=True,dtype={'code':str}).code.str.zfill(6).unique().tolist()
    np.random.default_rng(48).shuffle(codes)
    if len(sys.argv)>1:codes=sys.argv[1:]
    failed=[]
    with cf.ThreadPoolExecutor(4) as pool:
        for i,v in enumerate(pool.map(get,codes),1):
            if v:failed.append(v)
            if i%500==0:print(i,len(failed),flush=True)
    print('missing factors',failed)
