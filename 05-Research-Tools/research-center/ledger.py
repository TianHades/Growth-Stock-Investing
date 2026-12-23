"""Local append-only research journal. Standard library only. Dates are China calendar dates."""
from pathlib import Path
from contextlib import contextmanager
from datetime import date, datetime, timezone, timedelta
import csv, io, sys, hashlib, math, re, json, sqlite3, zlib, os, tempfile, shutil

BASE=Path(os.environ.get('RESEARCH_CENTER_HOME') or Path(__file__).resolve().parent).expanduser().resolve()
DB=BASE/'资料库'/'投研.sqlite3'
Z=timezone(timedelta(hours=8))
def now():return datetime.now(Z).isoformat(timespec='seconds')
def today():return now()[:10]
def sha(b):return hashlib.sha256(b).hexdigest()
def canonical(x):return json.dumps(x,sort_keys=True,ensure_ascii=False,separators=(',',':'),allow_nan=False)
def require(ok,msg):
    if not ok:raise ValueError(msg)
def valid(s):
    try:return bool(s and date.fromisoformat(s).isoformat()==s)
    except (TypeError,ValueError):return False
def atomic(path,b):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    if isinstance(b,str):b=b.encode('utf8')
    with tempfile.NamedTemporaryFile(dir=path.parent,delete=False) as f:
        f.write(b);f.flush();os.fsync(f.fileno())
    os.replace(f.name,path)

@contextmanager
def open_db(path=DB,create=False):
    p=Path(path)
    require(create or p.is_file(),'找不到原账本。请先核对目录或恢复备份，系统不会静默重建。')
    p.parent.mkdir(parents=True,exist_ok=True)
    db=sqlite3.connect(p,timeout=12);db.row_factory=sqlite3.Row
    try:
        db.execute('pragma foreign_keys=on');db.execute('pragma synchronous=full')
        if create:
            db.executescript('''
            create table if not exists blob(digest text primary key,raw blob not null);
            create table if not exists source(seq integer primary key,kind text not null,period text not null,
              cut text not null,label text not null,digest text not null references blob,logged text not null,
              unique(kind,period,digest));
            create table if not exists event(seq integer primary key,uid text not null unique,logged text not null,body text not null);
            create index if not exists sourceperiod on source(kind,cut,seq);
            pragma user_version=1;''')
            for t in ('event','blob','source'):
                for op in ('update','delete'):
                    db.execute(f"create trigger if not exists {t}_{op} before {op} on {t} begin select raise(abort,'只追加，改错请写新版本'); end")
            db.commit()
        require(db.execute('pragma user_version').fetchone()[0]==1,'账本版本不符')
        db.execute('begin immediate');yield db;db.commit()
    except BaseException:
        db.rollback();raise
    finally:db.close()

def _db_path(db):
    row=db.execute('pragma database_list').fetchone()
    f=row[2] if row else ''
    return Path(f) if f else None
def cas_dir(db):
    p=_db_path(db)
    return (p.parent/'原件库') if p else None
def cas_find(db,uid):
    p=_db_path(db)
    if not p:return None
    for root in (p.parent/'原件库',p.parent.parent/'原件库'):
        c=root/uid[:2]/(uid+'.zlib')
        if c.is_file():return c
    return None

def stash(db,kind,period,cut,label,b,revision=False):
    require(valid(cut) and cut<=today(),'资料截止日无效')
    uid=sha(b);old=db.execute('select * from source where kind=? and period=? order by seq desc',(kind,period)).fetchall()
    if any(r['digest']==uid for r in old):return False
    if old:require(cut>=old[0]['cut'],'新资料不能倒填在已有批次之前')
    require(not old or revision,'同一批次内容已改变，请检查来源后使用 --revision 明确保留修订版：'+label)
    cdir=cas_dir(db)
    if cdir is not None:
        cpath=cdir/uid[:2]/(uid+'.zlib')
        if not cpath.is_file():atomic(cpath,zlib.compress(b,6))
        else:require(sha(zlib.decompress(cpath.read_bytes()))==uid,'外部原件库摘要冲突：'+uid[:12])
        db.execute('insert or ignore into blob values(?,?)',(uid,b''))
    else:
        db.execute('insert or ignore into blob values(?,?)',(uid,zlib.compress(b,6)))
    db.execute('insert into source(kind,period,cut,label,digest,logged) values(?,?,?,?,?,?)',(kind,period,cut,label,uid,now()));return True
def raw(db,uid):
    row=db.execute('select raw from blob where digest=?',(uid,)).fetchone()
    require(row is not None,'找不到原件索引：'+uid[:12])
    if row['raw']:b=zlib.decompress(row['raw'])
    else:
        cpath=cas_find(db,uid)
        require(cpath is not None,'缺少外部原件文件：'+uid[:12])
        b=zlib.decompress(cpath.read_bytes())
    require(sha(b)==uid,'原件校验失败');return b
def rows(b):return list(csv.DictReader(io.StringIO(b.decode('utf-8-sig'),newline='')))
def sources(db,cut=None,known=None):
    return [dict(r) for r in db.execute('select * from source where cut<=? and logged<=? order by cut,seq',(cut or today(),known or '9999'))]

POOL=['初选','观察','重点','核心候选','模拟持有','等待证据','等待价格','已排除']
TYPES=['事实','产业判断','研究池','预测','核验任务','复核','模拟决策','经验','历史导入']
FIELDS='kind key name date topic summary source pub author risk due stage target amount unit peer base low high'.split()
def validate(e,allids):
    require(isinstance(e,dict) and set(e)<=set(FIELDS),'记录字段不符合模板：'+str(set(e)-set(FIELDS))[:90])
    for k in FIELDS:
        if k in ('amount','base','low','high'):continue
        require(isinstance(e.get(k,''),str) and len(e.get(k,''))<=8000,'文本字段无效：'+k)
    for k in ('kind','key','name','date','topic','summary','source','pub','author'):
        require(e.get(k,'').strip(),'记录缺少 '+k)
    kind=e['kind'];require(kind in TYPES,'记录类型错误')
    require(valid(e['date']) and valid(e['pub']) and e['pub']<=e['date']<=today(),'来源日必须不晚于判断日，判断日不能是未来')
    require(not e.get('due') or (valid(e['due']) and e['due']>e['date']),'核验日须在判断日之后')
    require(re.fullmatch(r'\d{6}|行业:[^\s]{1,45}|组合|方法',e['key']),'对象必须用六位代码、行业:名称、组合或方法')
    if kind in ('研究池','模拟决策'):
        require(re.fullmatch('[0-9]{6}',e['key']),'公司请使用六位代码')
    if kind=='研究池':require(e.get('stage') in POOL,'股票池状态不合法')
    if kind=='产业判断':require(e['key'].startswith('行业:'),'产业的对象需写成 行业:名称')
    if kind in ('预测','模拟决策'):
        n=e.get('amount');require(type(n) in (int,float) and math.isfinite(n) and e.get('unit'),'必须列数值和单位')
    if kind=='模拟决策':
        require(e.get('unit')=='%' and 0<=e['amount']<=100 and e.get('peer'),'模拟目标使用百分数，且要列替代项')
    for k in ('base','low','high'):
        if k in e:require(kind=='预测' and type(e[k]) in (int,float) and math.isfinite(e[k]),'预测区间或朴素基准不正确')
    if 'low' in e or 'high' in e:require('low' in e and 'high' in e and e['low']<=e['amount']<=e['high'],'基准值超出预测区间')
    if kind in ('预测','产业判断','核验任务','模拟决策') or (kind=='研究池' and e['stage'] not in ('初选','观察')):
        require(e.get('risk') and e.get('due'),'须有可反驳条件和下次核验日')
    if kind=='复核':
        ref=allids.get(e.get('target'));require(ref and ref.get('due') and ref['key']==e['key'] and ref['date']<=e['date'],'复核须引用本对象的在先任务或预测完整ID')
        require(not any(x['kind']=='复核' and x.get('target')==e['target'] for x in allids.values()),'该记录已有复核，请勿重复复核；未结事项请引用最新一条复核ID')
        while ref['kind']=='复核':ref=allids[ref['target']]
        require(e.get('stage') in ('兑现','证伪','延后','无法核实','部分兑现','撤销'),'请选择复核结果')
        if e['stage'] in ('延后','无法核实','部分兑现'):require(e.get('due') and e.get('risk'),'未结事项须设下一次核查')
        else:require(not e.get('due'),'已结事项不设下次日期；请另建新任务')
        if ref['kind']=='预测' and e['stage'] in ('兑现','证伪'):
            require(e.get('unit')==ref.get('unit') and type(e.get('amount')) in (int,float),'对照预测请填实际值并保持单位一致')
    if 'amount' in e:require(type(e['amount']) in (int,float) and math.isfinite(e['amount']),'数值无效')
    if kind!='复核':require(not e.get('target'),'目标ID只用于复核')
def events(db,cut=None,known=None):
    out=[]
    for r in db.execute('select * from event where logged<=? order by seq',(known or '9999',)):
        e=json.loads(r['body'])
        if not cut or e['date']<=cut:out.append({**e,'id':r['uid'],'seq':r['seq'],'logged':r['logged']})
    return sorted(out,key=lambda e:(e['date'],e['seq']))
def slot(e):
    k=e['kind'];return (k,e['key'],'' if k in ('研究池','模拟决策') else e.get('target') if k=='复核' else e['topic'])
def view(log):
    last={};done=set()
    for e in log:
        last[slot(e)]=e
        if e['kind']=='复核':done.add(e['target'])
    pending=sorted([e for e in last.values() if e.get('due') and e['id'] not in done],key=lambda e:(e['due'],e['key']))
    return list(last.values()),pending

def scored(log):
    last,_=view(log);out=[];reviews={e['target']:e for e in last if e['kind']=='复核'}
    direct={};series={}
    for e in log:
        if e['kind']!='预测':continue
        r=reviews.get(e['id'])
        while r and r['id'] in reviews:r=reviews[r['id']]
        direct[e['id']]=r
        if r and r['stage'] in ('兑现','证伪'):
            series[(e['key'],e['topic'],e['unit'])]=(r['amount'],r['date'])
    for e in log:
        if e['kind']!='预测':continue
        r=direct[e['id']]
        if r and r['stage'] in ('兑现','证伪'):
            final,actual,result,rdate=True,r['amount'],r['stage'],r['date']
        elif r and r['stage']=='撤销':
            final,actual,result,rdate=False,None,'撤销',r['date']
        elif (e['key'],e['topic'],e['unit']) in series:
            actual,rdate=series[(e['key'],e['topic'],e['unit'])]
            final,result=True,'同口径已结算'
        else:
            final,actual,result,rdate=False,None,(r['stage'] if r else '未结算'),(r['date'] if r else None)
        out.append(dict(id=e['id'],key=e['key'],name=e['name'],topic=e['topic'],date=e['date'],logged=e['logged'],
          author=e['author'],unit=e['unit'],forecast=e['amount'],actual=actual,result=result,
          review_date=rdate,error=round(actual-e['amount'],6) if final else None,
          abs_error=round(abs(actual-e['amount']),6) if final else None,baseline=e.get('base'),
          base_error=round(abs(actual-e['base']),6) if final and 'base' in e else None,
          in_range=int(e['low']<=actual<=e['high']) if final and 'low' in e else None,
          smape=(round(2*abs(actual-e['amount'])/(abs(actual)+abs(e['amount'])),6) if (abs(actual)+abs(e['amount']))>0 else 0.0) if final else None,
          range_ratio=round(e['high']/e['low'],4) if 'low' in e and e['low']>0 else None,
          interval_score=round((e['high']-e['low'])+10.0*max(0.0,e['low']-actual)+10.0*max(0.0,actual-e['high']),6) if final and 'low' in e else None))
    return out
def check_state(log):
    pools={};targets={}
    ordered=sorted(log,key=lambda r:(r['date'],r['seq']))
    i=0;n=len(ordered)
    while i<n:
        dt=ordered[i]['date']
        while i<n and ordered[i]['date']==dt:
            e=ordered[i];i+=1
            if e['kind']=='研究池':pools[e['key']]=e['stage']
            elif e['kind']=='模拟决策':targets[e['key']]=e['amount']
        require(sum(targets.values())<=100+1e-6,'模拟目标总权重超过100%，请先下调旧目标')
        for k,amt in targets.items():
            require(k in pools,'模拟决策对象须先加入研究池：'+k)
            if amt>0:
                require(pools[k]!='已排除','已排除标的须先将模拟目标归零：'+k)
                require(pools[k] in ('核心候选','模拟持有'),'非零模拟目标仅允许用于核心候选或模拟持有状态：'+k)
        for k,st in pools.items():
            if st=='模拟持有':require(targets.get(k,0)>0,'研究池标为模拟持有须对应非零模拟目标：'+k)
def append(db,items):
    log=events(db);by={e['id']:e for e in log};pending=[]
    next_seq=max((e['seq'] for e in log),default=0)
    for item in items:
        require(isinstance(item,dict),'每条记录须为对象')
        e={k:(v.strip() if isinstance(v,str) else v) for k,v in item.items() if v not in ('',None)}
        body=canonical(e);uid=sha(body.encode())
        if uid in by:continue
        validate(e,by)
        if e['kind']=='预测':
            require(all(x.get('unit')==e['unit'] for x in by.values() if slot(x)==slot(e)),'同一预测序列不能更换单位')
        next_seq+=1;stamp=now()
        by[uid]={**e,'id':uid,'seq':next_seq,'logged':stamp}
        pending.append((uid,stamp,body))
    check_state(by.values())
    for uid,stamp,body in pending:
        db.execute('insert into event(uid,logged,body) values(?,?,?)',(uid,stamp,body))
    return len(pending)

def import_events(db,b,label):
    pack=json.loads(b.decode('utf-8-sig'));items=[]
    if isinstance(pack,dict) and pack.get('format')=='growth-1':
        for r in pack['records']:
            f=r['form'];code=r['code'];require(re.fullmatch(r'\d{6}',code),'自填公司需补全六位代码后导入')
            items.append(dict(kind='历史导入',key=code,name=f['company'],date=f['date'],pub=f['date'],author='历史记录',topic='历史判断 · '+r['when'],source='旧版记录备份 '+r['when'],summary='；'.join(str(f.get(k,'')) for k in ('kind','driver','ev','capture','risk','test','debate','bridge'))))
    else:
        require(isinstance(pack,dict) and pack.get('format')=='research-1' and isinstance(pack.get('items'),list),'需要 research-1 记录包或受支持的旧版备份')
        items=pack['items']
    require(items,'包中没有正式记录；旧版草稿与练习不作为前瞻判断')
    n=append(db,items);stash(db,'导入包',sha(b),today(),label,b);return n

def parse_scan(b):
    doc=json.loads(b);return doc['companies'],doc['sectors']
def snapshot(db,directory,period,cut,revision=False):
    p=Path(directory);require(re.fullmatch(r'20\d\dQ[1-4]',period),'期间格式例如 2026Q3')
    y=int(period[:4]);q=int(period[-1]);end=f'{y}-{["03-31","06-30","09-30","12-31"][q-1]}'
    require(valid(cut) and cut>end and cut<=today(),'截面应在报告期末之后且不晚于今日')
    # Preserve the exact input bytes as well as the indexed representation for each revision.
    a=(p/'公司.csv').read_bytes();b=(p/'行业.csv').read_bytes();firms=rows(a);sects=rows(b)
    require(firms and sects and len({r['code'] for r in firms})==len(firms) and len({r['sector'] for r in sects})==len(sects),'公司或行业为空/重复')
    require(set('code name sector notice sales_yoy profit_better gross_delta core revenue cash_better status'.split())<=firms[0].keys(),'公司表字段不全')
    require(set('sector n sales_median growth_share profit_share gross_share both_share cash_share'.split())<=sects[0].keys(),'行业表字段不全')
    for r in firms:
        require(re.fullmatch(r'\d{6}',r['code']) and r['status'],'代码或状态缺失')
        if r['status']=='可比':
            require(valid(r['notice']) and end<r['notice']<=cut and math.isfinite(float(r['sales_yoy'])),'可比记录的日期/收入无效 '+r['code'])
            for k in ('notice_max','updated_max'):
                require(not r.get(k) or (valid(r[k]) and r[k]<=cut),'输入公告或更新晚于截点 '+r['code'])
            require(float(r['profit_better']) in (0,1) and r['sector'] and math.isfinite(float(r['core'])) and math.isfinite(float(r['revenue'])),'公司扣非或营业收入缺失 '+r['code'])
    for r in sects:
        require(int(r['n'])>=0,'行业分母为负')
        for k in ('growth_share','gross_share','profit_share','cash_share','both_share'):
            require(not r[k] or 0<=float(r[k])<=1,'比例超界 '+r['sector'])
    from collections import Counter
    cnt=Counter(r['sector'] for r in firms if r['status']=='可比')
    require(cnt and cnt==Counter({r['sector']:int(r['n']) for r in sects}),'请逐行业勾稽公司分母与行业样本数')
    for label,content in [('公司.csv',a),('行业.csv',b)]:stash(db,label,period,cut,period+'/'+label,content,revision)
    meta={}
    mp=p/'manifest.json'
    if mp.exists():
        try:
            m=json.loads(mp.read_text(encoding='utf-8'))
            if isinstance(m.get('config'),dict) and 'growth_threshold' in m['config']:meta['growth_threshold']=float(m['config']['growth_threshold'])
        except Exception:pass
    obj=canonical(dict(period=period,cut=cut,raw=[sha(a),sha(b)],companies=firms,sectors=sects,**meta)).encode()
    return stash(db,'全市场',period,cut,period+' 行业与公司',obj,revision)

def verify(db,full=False):
    require(db.execute('pragma integrity_check').fetchone()[0]=='ok','数据库损坏')
    require(not db.execute('pragma foreign_key_check').fetchall(),'原件索引丢失')
    require(db.execute("select count(*) from sqlite_master where type='trigger'").fetchone()[0]>=6,'缺少只追加保护')
    seen={}
    for r in db.execute('select * from event order by seq'):
        e=json.loads(r['body']);validate(e,seen);require(sha(canonical(e).encode())==r['uid'],'事件校验失败');seen[r['uid']]={**e,'id':r['uid'],'seq':r['seq'],'logged':r['logged']}
    check_state(seen.values())
    for s in db.execute('select * from source'):
        if full:
            b=raw(db,s['digest'])
            if s['kind']=='全市场':
                x=json.loads(b);require(x['period']==s['period'] and x['cut']==s['cut'],'截面索引不一致')
                for key,h in zip(('companies','sectors'),x['raw']):require(rows(raw(db,h))==x[key],'截面和所存原件不一致')
        else:
            row=db.execute('select length(raw) as n from blob where digest=?',(s['digest'],)).fetchone()
            require(row is not None,'找不到原件索引：'+s['digest'][:12])
            if row['n']==0:
                cpath=cas_find(db,s['digest'])
                require(cpath is not None and cpath.stat().st_size>0,'缺少外部原件文件：'+s['digest'][:12])
    return len(seen)

def backup(path=DB,dest=None):
    src=Path(path).resolve()
    require(src.is_file(),'找不到原账本');dest=(Path(dest) if dest else src.parent/'备份'/('投研_'+datetime.now(Z).strftime('%Y%m%d_%H%M%S_%f')+'.sqlite3')).resolve()
    dest.parent.mkdir(parents=True,exist_ok=True)
    with dest.open('xb'):pass
    a=sqlite3.connect(src);b=sqlite3.connect(dest)
    try:
        a.backup(b);a.row_factory=sqlite3.Row;b.row_factory=sqlite3.Row
        if dest.parent not in (src.parent,src.parent/'备份'):
            for r in a.execute('select digest from blob where length(raw)=0'):
                uid=r['digest'];src_c=cas_find(a,uid)
                require(src_c is not None,'缺少外部原件文件：'+uid[:12])
                dst_c=dest.parent/'原件库'/uid[:2]/(uid+'.zlib')
                if not dst_c.is_file():
                    dst_c.parent.mkdir(parents=True,exist_ok=True)
                    shutil.copyfile(src_c,dst_c)
        verify(b)
    finally:a.close();b.close()
    return dest

def migrate_cas(path=DB,dest=None):
    """Build a new slim SQLite ledger with all blobs extracted to <dest_dir>/原件库/ (never mutates path)."""
    src=Path(path).resolve();require(src.is_file(),'找不到原账本')
    require(dest is not None,'请指定迁移目标账本路径（不覆盖原文件）')
    dst=Path(dest).resolve();require(not dst.exists(),'迁移目标已存在，请指定新路径：'+str(dst))
    src_size=src.stat().st_size;cdir=dst.parent/'原件库'
    a=sqlite3.connect(src);a.row_factory=sqlite3.Row
    try:
        blobs=a.execute('select digest from blob order by digest').fetchall()
        srcs=a.execute('select seq,kind,period,cut,label,digest,logged from source order by seq').fetchall()
        evts=a.execute('select seq,uid,logged,body from event order by seq').fetchall()
        with open_db(dst,create=True) as b:
            for r in blobs:
                uid=r['digest'];data=raw(a,uid)
                cpath=cdir/uid[:2]/(uid+'.zlib')
                if not cpath.is_file():atomic(cpath,zlib.compress(data,6))
                else:require(sha(zlib.decompress(cpath.read_bytes()))==uid,'外部原件库摘要冲突：'+uid[:12])
                b.execute('insert into blob values(?,?)',(uid,b''))
            for r in srcs:
                b.execute('insert into source(seq,kind,period,cut,label,digest,logged) values(?,?,?,?,?,?,?)',
                          (r['seq'],r['kind'],r['period'],r['cut'],r['label'],r['digest'],r['logged']))
            for r in evts:
                b.execute('insert into event(seq,uid,logged,body) values(?,?,?,?)',
                          (r['seq'],r['uid'],r['logged'],r['body']))
            verify(b,full=True)
    finally:
        a.close()
    return dst,len(blobs),src_size,dst.stat().st_size
