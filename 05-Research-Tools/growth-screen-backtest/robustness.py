"""Diagnostics for the existing rules. No rule selection, fitting or retuning."""
import numpy as np
import pandas as pd
from market import ART, export
from backtest import CUTS, CAL, ENTRIES, simulate, stats, pick
from validate import apr


def run():
    z = pd.read_parquet(ART / 'observations.parquet')
    z = z[z.cut >= CUTS[24]].copy()
    rows, weights = [], {}
    for dt, d in z.groupby('cut'):
        g = pick(d)
        sel = {'pool':d, 'small':d[d.cap < 2e10], 'single':d[d.single],
               'growth':d.loc[g['growth']], 'APR':d[apr(d)]}
        for k, x in sel.items():
            weights.setdefault(k, [pd.Series(dtype=float)] * 24).append(x.code.value_counts() / len(x))
            rows.append(dict(cut=dt, model=k, n=len(x), hit=x.hit.mean(), hit2=x.hit2.mean(),
                             delayed=x.delayed_hit.mean(), negative=(x.ret3 < 0).mean() if x.ret3.notna().any() else np.nan))
    cohorts = pd.DataFrame(rows)
    result = []
    for metric, step in [('hit', 1), ('hit2', 2)]:
        f = cohorts.pivot(index='cut',columns='model',values=metric).dropna()
        for month in [4, 8, 10]:
            m = f[f.index.month == month]
            for offset in range(step):
                part = m.iloc[offset::step]
                for key in ['APR','growth','single']:
                    ref = 'small' if key == 'APR' else 'pool'
                    gap = part[key] - part[ref]
                    result.append(dict(metric=metric, month=month, start_year=part.index.year[0], strategy=key,
                                       reference=ref, batches=len(part), wins=int((gap > 0).sum()),
                                       hit=part[key].mean(), base_hit=part[ref].mean(), gap=gap.mean()))
    v = pd.DataFrame(result)
    export(v,'非重叠年度队列')
    print(v[v.metric == 'hit'].round(4).to_string(index=False))
    fresh, paths = [], {}
    for key, w in weights.items():
        for delay in [0,5]:
            b = simulate(w, 'fresh_' + key, delay=delay)
            fresh.append(dict(model=key,delay=delay,**stats(b,24,45)))
            if not delay: paths[key] = b.nav.loc[CAL[ENTRIES[24]-1]:]
    a = pd.DataFrame(fresh)
    print(a[['model', 'delay', 'cagr', 'mdd']].round(5).to_string(index=False))
    export(a, '后段现金重启')
    nav = pd.DataFrame(paths)
    ret = np.log(nav).diff().dropna()
    out = []
    # Remove the same calendar year for both series. No retuning or turnover reset.
    for k in ['APR', 'growth','single']:
        for base in ['pool','small']:
            for y in sorted(set(ret.index.year)):
                stay = ret[ret.index.year != y]
                rel = stay[k] - stay[base]
                out.append(dict(model=k, reference=base, excluded_year=y, days=len(stay),
                                annualized=np.expm1(stay[k].mean()*242),
                                control=np.expm1(stay[base].mean()*242),
                                annualized_ratio=np.expm1(rel.mean()*242)))
    report = pd.DataFrame(out)
    export(report,'现金重启_逐年排除')
    print(report[report.model=='APR'].round(4).to_string(index=False))


if __name__ == '__main__': run()
