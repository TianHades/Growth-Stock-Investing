"""Post-hoc controls: two choice sets x active renewal vs incumbency. Same cash-account simulator."""
try:
    from track import TRACK,targets,seat_plan,CUTS,CAL,ENTRIES,simulate,stats,save,apr,ART,pd,np
except ImportError:  # also allow `import tracking.compare` from the project root
    from .track import TRACK,targets,seat_plan,CUTS,CAL,ENTRIES,simulate,stats,save,apr,ART,pd,np

def run(n=400):
    x=pd.read_parquet(ART/'observations.parquet');x=x[apr(x)]
    p=pd.read_csv(TRACK/'原名单全程跟踪.csv',dtype={'code':str},parse_dates=['cut','origin']);p=p[(p.src=='提速')&(p.step==1)]
    fresh=[sorted(x.loc[x.cut==t,'code']) for t in CUTS];qualified=[sorted(p.loc[(p.cut==t)&p.passed,'code']) for t in CUTS]
    reports=[]
    # Full reset in both arms; random priority only, with no ex-post selection of a lucky path.
    for name,sets in [('新名单随机八席',fresh),('复核后随机八席',qualified)]:
        for j in range(n):
            w,_=seat_plan(sets,[set() for _ in CUTS],24,8,20261221+j)
            b=simulate(w,'rand');r=stats(b,24,45);reports.append(dict(group=name,trial=j,**r))
    hold=pd.read_csv(TRACK/'同规则随机补位.csv');hold=hold[hold.src=='提速'].rename(columns={'path':'trial'}).copy();hold['group']='复核后随机八席保留老仓'
    d=pd.concat([pd.DataFrame(reports),hold.drop(columns='src')],ignore_index=True);save(d,'集中与留仓对照')
    print(d.groupby('group')[['cagr','mdd','cash']].quantile([.05,.25,.5,.75,.95]).round(4).to_string())
    # Relative to the control arm's median instead of an undocumented fixed threshold.
    ref=float(d.loc[d.group=='新名单随机八席','cagr'].median())
    print(d.assign(above_ref=d.cagr>ref).groupby('group').above_ref.mean())
    # Flag differences between the two vintages clearly.
    cases=p[(p.cut>='2020-04-30')&p.hit.notna()].copy()
    cases['why']=np.select([~cases.known,~cases.confirm,cases.tt_cf<=0,cases.red],['报告未齐','营收或扣非未达门槛','经营现金流非正','毛利及营运资金双警报'],default='通过')
    v=cases.groupby('why').agg(count=('code','size'),met=('hit','sum'),double=('double','sum'),half=('half','sum'),median=('ret3','median')).reset_index();save(v,'错杀和漏放');print(v)
    assert all(len(g)==len(x[x.cut==t]) for t,g in p.groupby('origin'))
    assert not ((p.cut<=p.origin)|(p.passed&~p.known)).any()

if __name__=='__main__':run()
