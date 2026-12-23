import unittest
import pandas as pd,numpy as np
from market import ART,calendar,names,array
from panel import financial,RENAME,score,reaction
from backtest import trade,pick,ENTRIES,CUTS

class TestPipeline(unittest.TestCase):
    def test_disclosure_and_labels(self):
        z=pd.DataFrame({'q':list(pd.period_range('2007Q1','2026Q3',freq='Q'))*2,'code':['000001']*79+['600519']*79})
        z['quarter']=z.q.dt.quarter;z['report']=z.q.dt.to_timestamp('Q');z['notice']=z.report+pd.Timedelta('24D');z['ORG_TYPE']='通用'
        for col in RENAME.values():z[col]=z.quarter*(1.30**(z.report.dt.year-2010))
        z.loc[37,'notice']=pd.NaT;z.loc[52,'notice']=pd.Timestamp('2023-08-27')
        a=financial(z.copy());self.assertTrue(a.loc[20,'hit']);self.assertTrue(a.loc[20,'hit2']);self.assertAlmostEqual(a.loc[21,'g_rev'],.30)
        self.assertFalse(a.loc[37:45,'eligible'].any());self.assertFalse(a.loc[52,'eligible']);self.assertTrue(a.loc[99,'eligible']);self.assertTrue(pd.isna(a.loc[78,'hit']))
        z.loc[24,'rev']=np.nan;f=financial(z.copy());self.assertFalse(f.loc[20,'hit']);self.assertTrue(pd.isna(f.loc[25,'one_rev']))
        self.assertEqual(f.loc[20,'g_rev'],a.loc[20,'g_rev']);self.assertEqual(f.loc[20,'minr'],a.loc[20,'minr'])

    def test_execution(self):
        u,c,p,b,s,k=trade(np.zeros(2),1.,np.ones(2),np.array([1,2]),np.array([.5,.5]),.002,.003,np.zeros(2))
        self.assertAlmostEqual(c,.499);self.assertEqual(k,1);self.assertEqual(u[1],0)
        u,c,p,b,s,k=trade(u,c,np.ones(2),np.array([3,1]),np.zeros(2),.002,.003,p);self.assertEqual(p[0],.5)
        u,c,p,b,s,k=trade(u,c,np.ones(2),np.array([1,1]),None,.002,.003,p);self.assertAlmostEqual(c,.9975)
        self.assertEqual(p[0],0);self.assertEqual(u[0],0)

    def test_screener_boundaries(self):
        from scan import FIELDS,screen
        row=dict(zip(FIELDS,['2026-10-31','000001','示范','2026-10-30','20','1','41%','20%','45%','45%','10%']+['']*8+['1%']))
        for key,value,expected in [('总市值亿','200',0),('当季扣非同比','25%',0),('公告相对反应','',0),('TTM收入同比','50%',0),('上季收入同比','41%',0),('公告相对反应','0.01',1)]:
            self.assertEqual(screen([{**row,key:value}])[0]['提速'],expected)
        with self.assertRaises(ValueError):screen([{**row,'九季三表最晚公告日':'2026-11-01'}])
        with self.assertRaises(ValueError):screen([row,row])

    @unittest.skipUnless((ART/'panel.parquet').exists(),'requires full accounting panel')
    def test_screener_all_batches(self):
        from scan import screen,FIELDS
        from validate import apr
        z=pd.read_parquet(ART/'panel.parquet');z['cap_100m']=z.cap/1e8;z['base_positive']=(z.past4core>0).astype(int)
        cols=['cut','code','name','asof','cap_100m','base_positive','g_rev','last_rg','g_earn','g_core','t_rev','t_core','minr','core_inc','roe','cfa','cash','dgm','mom','reaction']
        for dt,d in z.groupby('cut'):
            sample=d[cols].copy();sample.columns=FIELDS
            for k in [FIELDS[0],FIELDS[3]]: sample[k]=sample[k].dt.strftime('%Y-%m-%d')
            result=screen(sample.fillna('').astype(str).to_dict('records'))
            for label,ids in [('成长前40',d.loc[pick(d)['growth'],'code']),('提速',d.loc[apr(d),'code']),('单季三高',d.loc[d.single,'code'])]:
                self.assertEqual(set(ids),{r['代码'] for r in result if r[label]},(dt,label))

    @unittest.skipUnless((ART/'panel.parquet').exists(),'requires compiled tape and panel')
    def test_no_forward_field_in_picks(self):
        d=pd.read_parquet(ART/'panel.parquet');assert not d.duplicated(['cut','code']).any()
        self.assertTrue((d['asof']<=d.cut).all());self.assertTrue((d.notice<=d.cut).all())
        self.assertTrue(d.already_gone.any())
        for k,t in enumerate(CUTS):
            self.assertGreater(calendar().index[ENTRIES[k]],t);x=d[d.cut==t].copy();p1=pick(x)
            for col in ['hit','hit2','delayed_hit','f_rev','f_core','f2_rev','f2_core','already_gone','sector','name','updated','ui','ub','uc']:
                x[col]=0
            p2=pick(score(x))
            for key in p1:np.testing.assert_array_equal(p1[key],p2[key])

    @unittest.skipUnless((ART/'close.npy').exists(),'requires compiled tape')
    def test_reaction_weekend_cutoff(self):
        cal=calendar().index;code=names().index[0]
        d=pd.DataFrame({'code':[code,code],'notice':[pd.Timestamp('2023-04-29'),pd.Timestamp('2023-04-30')],'cut':[pd.Timestamp('2023-04-30'),pd.Timestamp('2023-04-30')]})
        ans=reaction(d)
        self.assertTrue(np.isfinite(ans).all())
        cut_pos=CUTS.index(pd.Timestamp('2023-04-30'))
        self.assertLess(cal.searchsorted(pd.Timestamp('2023-04-30'),'right'),ENTRIES[cut_pos])

    @unittest.skipUnless((ART/'close.npy').exists(),'requires compiled tape')
    def test_halt_adjustment(self):
        cal=calendar().index;cl=array('close');raw=array('raw')
        # Generic suspension rule: once more than 60 sessions have passed without a
        # traded price, the marked series is flat at zero before the next trade.
        for j in range(raw.shape[1]):
            seen=np.flatnonzero(raw[:,j]>0)
            for k in np.flatnonzero(np.diff(seen)>60):
                self.assertEqual(cl[seen[k+1]-1,j],0)
        self.assertEqual((cal.strftime('%m%d')=='0101').sum(),0)

if __name__=='__main__':unittest.main(verbosity=2)
