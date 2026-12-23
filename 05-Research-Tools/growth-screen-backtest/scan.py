"""Standalone, offline CSV screener; Python 3.10+ standard library only. One full eligible pool per CSV."""
import argparse
import csv
import datetime as dt
import math
from pathlib import Path

FIELDS = ['截面日','代码','简称','九季三表最晚公告日','总市值亿','上年TTM扣非为正',
          '当季收入同比','上季收入同比','当季归母同比','当季扣非同比','TTM收入同比','TTM扣非同比',
          '近四季最低收入同比','TTM扣非增量除期初资产','扣非ROE','经营现金除期末资产','经营现金除归母',
          'TTM毛利率变化','六个月复权回报','公告相对反应']
OUTPUT = ['截面日','代码','简称','提速','成长前40','单季三高','基础提速不看反应','成长排名','成长分','G','Q','M']


def numeric(s):
    s = s.strip()
    if not s: return math.nan
    value = float(s[:-1]) / 100 if s.endswith('%') else float(s)
    if not math.isfinite(value): raise ValueError('缺失值应为空白，不可使用无穷或 NaN 字符串')
    return value


def rank(values):
    ordered = sorted((v,i) for i,v in enumerate(values) if math.isfinite(v))
    result = [.5] * len(values)
    lo = 0
    while lo < len(ordered):
        hi = lo+1
        while hi < len(ordered) and ordered[hi][0]==ordered[lo][0]: hi += 1
        pct = (lo+1+hi) / (2*len(ordered))
        for _,i in ordered[lo:hi]: result[i] = pct
        lo = hi
    return result


def screen(records):
    if not records: raise ValueError('请输入同一天完整的合格盈利池')
    rows, seen = [], set()
    cut = dt.date.fromisoformat(records[0]['截面日'])
    if (cut.month,cut.day) not in [(4,30),(8,31),(10,31)]: raise ValueError('日期应为 4/30、8/31 或 10/31')
    for i, src in enumerate(records,2):
        code = src['代码'].strip().zfill(6)
        if not (code.isdigit() and len(code)==6 and code.startswith(('00','30','60','68'))) or code in seen:
            raise ValueError(f'第 {i} 行：代码无效或重复')
        seen.add(code)
        last = dt.date.fromisoformat(src['九季三表最晚公告日'])
        period_end = {4:(3,31),8:(6,30),10:(9,30)}[cut.month]
        if src['截面日']!=cut.isoformat() or not (dt.date(cut.year,*period_end)<last<=cut):
            raise ValueError(f'第 {i} 行：混入其他截面或公告时间不合格')
        x = {k:numeric(src[k]) for k in FIELDS[4:]}
        if not x['总市值亿']>=20 or x['上年TTM扣非为正'] not in (0,1):
            raise ValueError(f'第 {i} 行：请检查市值单位或正基数标志')
        y,prev,earn,core,tt = (x[k] for k in FIELDS[6:11])
        base = y>0 and core>0 and tt>=.10 and x['上年TTM扣非为正']==1
        step = base and tt<.50 and y>tt and y>prev and core>.25 and x['总市值亿']<200
        rows.append({'截面日':src['截面日'],'代码':code,'简称':src['简称'], 'x':x,'base':base,
                     '提速':int(step and x['公告相对反应']>0),'单季三高':int(y>.4 and earn>.4 and core>.4),
                     '基础提速不看反应':int(step),'成长前40':0,'成长排名':''})
    for label, cols in [('G',[6,10,12,11,13]),('Q',[14,15,16,17]),('M',[18,19])]:
        ranks = [rank([r['x'][FIELDS[j]] for r in rows]) for j in cols]
        for r, vals in zip(rows,zip(*ranks)): r[label] = sum(vals)/len(vals)
    for r in rows: r['成长分'] = .55*r['G']+.30*r['Q']+.15*r['M']
    eligible = sorted((r for r in rows if r['base']),key=lambda r:(-r['成长分'],r['代码']))
    for i, r in enumerate(eligible,1): r['成长排名']=i; r['成长前40']=int(i<=40)
    rows.sort(key=lambda r:(-r['提速']-r['成长前40'],-r['成长前40'],-r['单季三高'],r['代码']))
    return [{k:r[k] for k in OUTPUT} for r in rows]


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description='离线重筛完整的单期盈利池，生成所有公司的入选标志。不联网，不下单。')
    cli.add_argument('source',type=Path);cli.add_argument('out',type=Path)
    args = cli.parse_args()
    with args.source.open(encoding='utf-8-sig',newline='') as f:
        data = csv.DictReader(f)
        if data.fieldnames != FIELDS: cli.error('列名和顺序须与「复筛输入示例」一致')
        result = screen(list(data))
    if args.out.exists(): cli.error('输出已存在，请另取文件名以保留历史名单')
    with args.out.open('x',encoding='utf-8-sig',newline='') as f:
        w = csv.DictWriter(f,fieldnames=OUTPUT);w.writeheader();w.writerows(result)
    print(len(result),'家。', {k:sum(r[k] for r in result) for k in OUTPUT[3:7]})
