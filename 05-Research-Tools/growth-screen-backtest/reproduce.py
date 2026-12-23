"""Re-run the fixed historical snapshot. No network and no personal configuration."""
import argparse, sys, hashlib, time
from pathlib import Path
import numpy as np,pandas as pd
import market
from paths import ROOT, DATA, OUTPUT, CACHE, RESULTS, DAILY, FACTORS, REPORTS

def _record_path(p):
    for base in (ROOT, DATA, OUTPUT):
        try:return str(p.relative_to(base))
        except ValueError:pass
    return str(p)

def manifest():
    records=[]
    specs=[(DATA,'GINCOME_*.parquet'),(DATA,'GBALANCE_*.parquet'),(DATA,'GCASHFLOW_*.parquet'),
           (DATA/'raw','*'),(DATA/'clean','*'),(DAILY,'*.parquet'),(FACTORS,'*.json'),
           (CACHE,'*.parquet'),(REPORTS,'*.pdf'),(REPORTS,'*.json'),(ROOT,'*.py'),(ROOT,'*.md')]
    for folder,pat in specs:
        if not folder.exists():continue
        for p in sorted(folder.glob(pat)):
            if not p.is_file():continue
            if folder==CACHE and p.stem not in ('master','index','shares','display'):continue
            records.append((_record_path(p),p.stat().st_size,hashlib.sha256(p.read_bytes()).hexdigest()))
    market.export(pd.DataFrame(records,columns=['path','bytes','sha256']),'输入校验')

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--rebuild',action='store_true',help='reconstruct adjusted daily matrices and accounting panel from snapshots')
    parser.add_argument('--check',action='store_true',help='verify hashes of inputs against the last run')
    a=parser.parse_args()
    if a.check:
        hashes=pd.read_csv(RESULTS/'输入校验.csv');bad=[]
        for rec in hashes.itertuples():
            p=Path(rec.path)
            if not p.is_absolute():
                candidates=[base/rec.path for base in (ROOT,DATA,OUTPUT)]
                p=next((x for x in candidates if x.exists()),candidates[0])
            if not p.exists() or hashlib.sha256(p.read_bytes()).hexdigest()!=rec.sha256:bad.append(rec.path)
        print('snapshot differences:',bad);sys.exit(int(bool(bad)))
    t=time.monotonic();print('Python',sys.version,'pandas',pd.__version__,'NumPy',np.__version__,flush=True)
    market.reference()
    if a.rebuild or not (market.ART/'panel.parquet').exists():
        assert len(list(DATA.glob('*.parquet')))==237,'quarterly inputs incomplete (expected 79 quarters x 3 statements)'
        assert len(list(DAILY.glob('*.parquet')))>=5568,'daily inputs incomplete'
        assert len(list(FACTORS.glob('*.json')))>=5400,'adjustments incomplete'
        market.tape();market.mkt_data()
        import panel
        panel.build()
    import unittest,test_research
    if not unittest.TextTestRunner().run(unittest.defaultTestLoader.loadTestsFromModule(test_research)).wasSuccessful():sys.exit(1)
    import backtest,evidence,checks
    backtest.run();evidence.main();checks.limits();checks.pool_strength();checks.lagged()
    import explore,events,validate,extension,selection_bias,robustness,revisions
    explore.run();events.run();validate.run();extension.run();selection_bias.run();robustness.run()
    revisions.run()
    manifest()
    print('elapsed sec',round(time.monotonic()-t,2))
