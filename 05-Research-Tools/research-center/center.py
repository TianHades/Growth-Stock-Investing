"""投研中心：python center.py --help。无联网依赖，除初始化外只从本地账本导出。"""
from ledger import (BASE,DB,FIELDS,POOL,TYPES,open_db,append,import_events,snapshot,verify,backup,migrate_cas,raw,rows,events,
                    stash,sources,parse_scan,view,scored,slot,canonical,atomic,now,today,require,valid)
from pathlib import Path
import argparse,sys,re,io,json,csv,sqlite3,math
from collections import Counter

def priceset(db,file,quote_day,cut,revision=False):
    require(valid(quote_day) and valid(cut) and quote_day<=cut<=today(),'报价日/资料日不合法')
    b=Path(file).read_bytes();data=json.loads(b.decode('utf-8-sig'))
    require(isinstance(data,list) and data and len({r['code'] for r in data})==len(data),'价格截面为空或代码重复')
    for r in data:
        require(re.fullmatch(r'\d{6}',r['code']) and isinstance(r['basis'],str) and r['basis'].strip(),'缺少公司代码或报价依据')
        for k in ['pe','price','shares','cap','oldPrice','oldShares','old']:
            require(type(r[k]) in (int,float) and math.isfinite(r[k]) and r[k]>0,'价格/股本/估值数值应为正数')
        require(valid(r['oldDate']) and r['oldDate']<quote_day,'请填写更早的基准价格日期')
        require(abs(r['oldPrice']*r['oldShares']/1e8-r['old'])<1e-6 and abs(r['price']*r['shares']/1e8-r['cap'])<1e-6,'价格股本勾稽失败')
    return stash(db,'价格检验',quote_day,cut,Path(file).name,b,revision)

def selection(db,asof=None,known=None):
    cut=asof or today();require(valid(cut) and cut<=today(),'选择有效的历史截止日')
    if known:require(re.fullmatch(r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\+08:00',known),'入库时刻格式示例 2026-01-02T09:30:00+08:00')
    ss=sources(db,cut,known);log=events(db,cut,known);last,pending=view(log)
    scans={};documents={};replay=[];origin={};prices=[];priceDay=''
    for s in ss:
        tag=s['kind']
        if tag=='全市场':scans[s['period']]=s
        elif tag=='名单对照':replay=json.loads(raw(db,s['digest']))
        elif tag=='初筛原表':origin={r['当期代码']:r for r in rows(raw(db,s['digest']))}
        elif tag=='报告':documents[s['period']]=raw(db,s['digest']).decode('utf-8-sig')
        elif tag=='价格检验' and s['period']>=priceDay:
            prices=json.loads(raw(db,s['digest']).decode('utf-8-sig'));priceDay=s['period']
    frames=[]
    cfg_thr=0.15
    for cand_cfg in (BASE/'扫描'/'config.json', BASE.parent/'market-scan'/'config.json'):
        if cand_cfg.is_file():
            try:cfg_thr=float(json.loads(cand_cfg.read_text(encoding='utf-8')).get('growth_threshold',0.15));break
            except Exception:pass
    for p,s in sorted(scans.items())[-2:]:
        blob_bytes=raw(db,s['digest']);doc=json.loads(blob_bytes);c,g=doc['companies'],doc['sectors']
        thr=float(doc.get('growth_threshold',cfg_thr))
        cols='code name sector notice sales_yoy profit_better both_better gross_delta core revenue cash_better status'.split()
        # A later disclosure/update may be present in a source file for auditing;
        # never show its financial values in the public-date view.
        frames.append({'period':p,'cut':s['cut'],'total':len(c),'n':sum(r['status']=='可比' for r in c),'sectors':g,'growth_threshold':thr,
                       'firms':{r['code']:{k:r.get(k,'') if r['status']=='可比' or k in ('code','name','sector','status') else '' for k in cols if k in r or k!='both_better'} for r in c}})
    if len(frames)==2:
        left,right=(f['firms'] for f in frames);t_left,t_right=(f['growth_threshold'] for f in frames);pairs={}
        for code,r in right.items():
            a=left.get(code)
            if not a or a['sector']!=r['sector'] or a['status']!='可比' or r['status']!='可比':continue
            pairs.setdefault(r['sector'],[]).append((a,r))
        def both(x,thr):
            bb=x.get('both_better','')
            if bb not in ('',None):return int(float(bb)==1)
            return int(float(x['sales_yoy'])>=thr and float(x['profit_better'])==1)
        for g in frames[-1]['sectors']:
            sample=pairs.get(g['sector'],[]);g['commonN']=len(sample)
            g['commonChange']=sum(both(r,t_right)-both(a,t_left) for a,r in sample)/len(sample) if sample else None
    for f in frames[0:-1]:f.pop('firms')
    return dict(asof=cut,known=known,logged=max([e['logged'] for e in log]+[s['logged'] for s in ss],default='—'),sources=ss,frames=frames,
                log=log,last=[e['id'] for e in last],pending=[e['id'] for e in pending],replay=replay,origin=origin,docs=documents,prices=prices,scores=scored(log),
                priceDay=priceDay,stages=POOL,kinds=[x for x in TYPES if x!='历史导入'])

NUM_STR=re.compile(r'[+-]?(?:\d+(?:\.\d*)?|\.\d+)%?')
def csv_bytes(data,keys):
    buf=io.StringIO(newline='');w=csv.DictWriter(buf,keys,extrasaction='ignore');w.writeheader()
    for d in data:
        row={}
        for k,v in d.items():
            if isinstance(v,str):
                s=v.lstrip()
                if s.startswith(('=','@','+','-')) and not NUM_STR.fullmatch(s):v="'"+v
            row[k]=v
        w.writerow(row)
    return buf.getvalue().encode('utf-8-sig')

def handoff(data):
    by={e['id']:e for e in data['log']};last=[by[i] for i in data['last']];tasks=[by[i] for i in data['pending']]
    groups=Counter(e['stage'] for e in last if e['kind']=='研究池');w=sum(e['amount'] for e in last if e['kind']=='模拟决策')
    lines=['# 投研中心 · 从这里接着做','',f"资料视图截至 {data['asof']}；最近入库 {data['logged']}；共 {len(by)} 条事件。只读交接稿，由账本生成，不在此手改。",'',
           '**约定**：原则初选 → 主动研究 → 同业比较 → 证伪与逐步排除 → 核心候选（纯投研，不管仓位）。禁止用行业排名代替公司研究，禁止代管仓位或自动交易。','',
           '1. 新对话先读本页、README 与最近的公司记录。检查落款日期；旧观点不等于今日观点。',
           '2. 优先处理到期事项。查原始公告与一个独立来源，先结算上次判断，再另记本次变动；证据不足写待核。',
           '3. 用「新增记录」生成记录包，或按 README 的字段规则编写，追加后重读本页。不得直接编辑数据库或派生表。历史重建不能算作事前预测。','',
           '## 覆盖与状态','']
    for f in data['frames']:lines.append(f"- {f['period']} | 资料截点 {f['cut']} | 可比 {f['n']} / 文件记录 {f['total']}；行业分母见归档的扫描口径。")
    lines+=['- '+'，'.join(f'{k} {groups[k]}' for k in POOL if k!='模拟持有' or groups[k]>0),
            (f'- 历史兼容模拟目标合计 {w:g}%；预留现金 {100-w:g}%。仅为研究假设，不代表成交。' if w>0 else '- 定位：纯基本面投研（不管仓位；不分配仓位权重，历史兼容模拟目标合计 0%）。')]
    if data['priceDay']:lines.append('- 最近一期价格测算：'+data['priceDay']+' 收盘，并非实时行情。')
    lines+=['','## 优先研究的公司','']
    order={'核心候选':0,'重点':1,'模拟持有':2}
    for e in sorted([x for x in last if x['kind']=='研究池' and x['stage'] in order],key=lambda x:order[x['stage']]):
        lines.append(f"- **{e['name']} {e['key']}**（{e['stage']}）：{e['summary']}")
    lines+=['','## 产业假说及反证','']
    for e in last:
        if e['kind']=='产业判断':lines+=['- **'+e['name']+'**：'+e['summary']+' 反证：'+e['risk']]
    lines+=['','## 下一步核验（按日期；完整 ID 用于复核）','']
    for e in tasks:
        lines+=[f"- {e['due']}｜{e['key']} {e['name']} · {e['topic']}（{e['kind']}）：{e.get('risk','')}  ",f"  原记录 `{e['id']}`"]
    lines+=['','## 最新非初选记录','']
    for e in [x for x in data['log'] if x.get('stage')!='初选'][-12:][::-1]:lines+=[f"- {e['date']}｜{e['name']} · {e['kind']}：{e['summary']}"]
    lines+=['','## 下次可直接交给研究员','', '> 读取投研中心交接稿与账本，按今天的资料边界处理已到期和最接近到期的核验项。给出日期、来源、新事实、未变项及反证，先复核旧记录再追加新判断；不直接修改旧资料。更新之后校验、备份并说明还不知道什么。','']
    return '\n'.join(lines)

def export(data,out=BASE):
    out=Path(out);p=out/'导出';by={e['id']:e for e in data['log']};last=[by[i] for i in data['last']];tasks=[by[i] for i in data['pending']]
    keys=['seq','id','logged']+FIELDS
    for name,tab in [('全部历史',data['log']),('研究池',[e for e in last if e['kind']=='研究池']),('核验清单',tasks),('模拟目标',[e for e in last if e['kind']=='模拟决策']),('复核与经验',[e for e in data['log'] if e['kind'] in ('复核','经验')])]:
        atomic(p/(name+'.csv'),csv_bytes(tab,keys))
    series={};changes=[]
    for e in data['log']:
        if e['kind']=='预测':
            old=series.get(slot(e));series[slot(e)]=e;changes.append(dict(e,previous=old['amount'] if old else '',change=round(e['amount']-old['amount'],6) if old else ''))
    atomic(p/'预测版本.csv',csv_bytes(changes,keys+['previous','change']))
    atomic(p/'预测误差.csv',csv_bytes(data['scores'],'key name date logged topic author unit forecast actual result review_date error abs_error smape baseline base_error in_range range_ratio interval_score id'.split()))
    atomic(p/'批次索引.csv',csv_bytes(data['sources'],'seq kind period cut label digest logged'.split()))
    atomic(p/'初选迁移演练.csv',csv_bytes(data['replay'],'code name change old new passed'.split()))
    atomic(p/'事件.jsonl',''.join(canonical(e)+'\n' for e in data['log']))
    atomic(out/'接续研究.md',handoff(data))
    template=(BASE/'界面.template').read_text(encoding='utf8');require(template.count('/*BUNDLE*/')==1,'检查模板')
    # Only trust application code. Every note, including markdown, is displayed escaped.
    atomic(out/'投研中心.html',template.replace('/*BUNDLE*/',canonical(data).replace('<','\\u003c').replace('>','\\u003e').replace('&','\\u0026')))
    print('视图',data['asof'],'事件',len(by),'待核',len(tasks),'公司',sum(e['kind']=='研究池' for e in last),'目录',out)

def init(db):
    from seed import start
    return start(db)

def apply_file(file,path=DB,out=BASE):
    b=Path(file).read_bytes();require(len(b)<12_000_000,'请将单个记录包控制在12MB内')
    old=backup(path)
    with open_db(path) as db:
        n=import_events(db,b,Path(file).name);verify(db);d=selection(db)
    export(d,out);return n,old

def main():
    parser=argparse.ArgumentParser(description='本地投研中心：只追加，按披露日和实际入库时间分别回查')
    sub=parser.add_subparsers(dest='cmd',required=True)
    for k,desc in [('init','首次建库；相同批次幂等'),('build','重建当前交付视图'),('backup','新建并校验备份'),('queue','显示待核验事项')]:sub.add_parser(k,help=desc)
    v=sub.add_parser('verify',help='校验数据库、归档索引和事件（加 --full 全量解压核对原件哈希）');v.add_argument('--full',action='store_true')
    m=sub.add_parser('migrate',help='将旧版内嵌原件账本无损迁移至外部原件库新副本（不覆盖原文件）');m.add_argument('dest')
    a=sub.add_parser('import',help='追加 research-1 记录包或受支持的旧版正式记录');a.add_argument('file')
    a=sub.add_parser('scan',help='导入新期公司、行业表；不改研究池');a.add_argument('folder');a.add_argument('period');a.add_argument('cut');a.add_argument('--revision',action='store_true')
    a=sub.add_parser('prices',help='导入未复权价格和股本的完整对照截面');a.add_argument('file');a.add_argument('quote_day');a.add_argument('cut');a.add_argument('--revision',action='store_true')
    a=sub.add_parser('report',help='附加已完成的 Markdown 核查稿');a.add_argument('file');a.add_argument('label');a.add_argument('cut');a.add_argument('--revision',action='store_true')
    a=sub.add_parser('asof',help='按资料日回看；可同时限定当时已经入库');a.add_argument('cut');a.add_argument('--known')
    a=sub.add_parser('extract',help='按批次索引提取原件到新文件');a.add_argument('seq',type=int);a.add_argument('file')
    a=sub.add_parser('restore',help='将已校验备份克隆到指定新文件，不覆盖原账本');a.add_argument('file');a.add_argument('dest')
    a=sub.add_parser('company',help='列出对象所有历史记录及完整ID');a.add_argument('key')
    args=parser.parse_args();cmd=args.cmd
    if cmd=='backup':print(backup());return
    if cmd=='restore':print(backup(args.file,args.dest));return
    if cmd=='migrate':
        dst,n_blobs,old_sz,new_sz=migrate_cas(DB,args.dest)
        print(f'迁移完成：{dst}（原件 {n_blobs} 项已转外部原件库，数据库 {old_sz/1024:.1f} KiB -> {new_sz/1024:.1f} KiB）');return
    if cmd=='import':print('新增事件 / 变动前备份：',apply_file(args.file));return
    if cmd in ('scan','report','prices','init') and DB.is_file():print('变动前备份',backup())
    with open_db(create=cmd=='init') as db:
        if cmd=='init':print('新事件',init(db))
        if cmd=='scan':print('新增扫描',snapshot(db,args.folder,args.period,args.cut,args.revision))
        if cmd=='prices':print('新增价格截面',priceset(db,args.file,args.quote_day,args.cut,args.revision))
        if cmd=='report':
            b=Path(args.file).read_bytes();b.decode('utf-8-sig');print('新增文档',stash(db,'报告',args.label,args.cut,Path(args.file).name,b,args.revision))
        if cmd=='verify':
            cnt=verify(db,full=args.full)
            print(('完整性通过（含全量原件哈希），事件数' if args.full else '完整性通过，事件数'),cnt);return
        if cmd=='extract':
            r=db.execute('select * from source where seq=?',(args.seq,)).fetchone();require(r,'不存在该批次');b=raw(db,r['digest'])
            with Path(args.file).open('xb') as f:f.write(b)
            print(r['label'],len(b));return
        if cmd in ('queue','company'):
            log=events(db);result=view(log)[1] if cmd=='queue' else [e for e in log if e['key']==args.key]
            for e in result:print(canonical(e))
            return
        verify(db);data=selection(db,args.cut,args.known) if cmd=='asof' else selection(db)
    out=BASE
    if cmd=='asof':out=BASE/'回看'/(args.cut+('_入库至'+args.known.replace(':','') if args.known else '_资料口径'))
    export(data,out)
    if cmd=='init':print('初始备份',backup())
if __name__=='__main__':
    try:main()
    except (ValueError,sqlite3.Error,KeyError,OSError) as ex:sys.exit('未正常完成：'+str(ex))
