"""Offline unit tests for the Korean scoring engine. No network access."""
import copy
import unittest
from datetime import date
import update_fundamentals as f


class FundamentalTests(unittest.TestCase):
    def setUp(self):
        self.ann = [dict(year=2025+i, month=12, est=i>0, eps=v, op=v, rev=1000)
                    for i, v in enumerate((50, 100, 125, 150))]
        self.m = dict(fy0='2026E', fy1='2027E', latest_q='2026Q3', has_consensus=True,
                      revision_fy='2027E', revision_3m=5, rev_op_3m=5, rev_op_1m=2,
                      bps=1000, ttm_eps=120, fwd_eps=125, roe=10, target=2000, dps=10)
        self.row = dict(metrics=self.m, price=1250, price_date='2026-12-23', annual=[],
                        data_date='2026-12-23', marketcap=3e11)
        self.old = {'items': {'x': self.row}, 'meta': {'as_of': '2026-12-23'}}

    def test_model_totals(self):
        for model in f.MODELS.values():
            self.assertEqual(100, sum(w for _, _, w in model['items']))
        self.assertEqual([25,20,25,20,10], [sum(w for k,_,w in f.MODELS['default']['items'] if k==g) for g in f.GROUPS])

    def test_new_year(self):
        for day in (date(2026,12,31), date(2027,1,1)):
            m, tables = f.compute_metrics({'wr_annual':self.ann},1250,day)
            self.assertEqual('2027E vs 2026E',m['growth_basis'])
            self.assertEqual('2027E',m['revision_fy'])
            self.assertAlmostEqual(125,m['fwd_eps'],delta=.1)
            row = dict(metrics=m, price=1250, **tables)
            f.derive_extra(row)
            f.derive_value_metrics(row,day)
            self.assertAlmostEqual(20,m['peg_growth'],delta=.2)
            self.assertAlmostEqual(.5,m['peg'],delta=.01)
        self.ann[1]['est'] = False
        self.assertEqual('2028E vs 2027E',f.compute_metrics({'wr_annual':self.ann},1250,date(2027,2,5))[0]['growth_basis'])

    def test_missing_outer_fy_and_negative_base(self):
        a,b,_,_ = f.forward_eps_pair(self.ann[:-1],date(2026,10,30))
        self.assertIsNotNone(a)
        self.assertIsNone(b)
        self.assertIsNone(f.pct_change(10,-1))
        self.assertIsNone(f.forward_eps_pair(self.ann[-1:],date(2026,10,30))[0])
        self.assertEqual('NEG',f.metric_value_for_score('fper',{'fwd_eps_negative':True,'per':10})[0])

    def test_other_fiscal_year(self):
        for r in self.ann:
            r['month']=3
        a,b,_,_ = f.forward_eps_pair(self.ann,date(2026,3,31))
        self.assertEqual((125,150),(a,b))

    def test_acceleration_and_history(self):
        self.m.update(rev_op_1m=10,rev_op_3m=33.1,pbr=2)
        self.row['fin']={'pbr_band':{'n':4,'med':2}}
        f.derive_value_metrics(self.row,date(2026,12,23))
        self.assertAlmostEqual(0,self.m['revision_accel'])
        self.assertEqual(1,self.m['pbr_relative'])
        self.m.update(rev_op_1m=None,rev_eps_1m=30)
        f.derive_value_metrics(self.row,date(2026,12,23))
        self.assertIsNone(self.m['revision_accel'])

    def repair(self,kind='wr:annual',**changes):
        now=copy.deepcopy(self.row)
        now.update(price=1500,price_date='2026-12-24',errors=[kind+':timeout'])
        now['metrics'].update(changes)
        f.restore_inputs({'x':now},self.old,date(2026,12,24))
        return now

    def test_repair(self):
        x=self.repair(fy1=None)
        self.assertEqual('carry',x['quality']['state'])
        self.assertAlmostEqual(12,x['metrics']['fper'])
        self.assertAlmostEqual(1.5,x['metrics']['pbr'])
        self.assertAlmostEqual(100/3,x['metrics']['upside'])
        self.assertTrue(f.top20_eligibility(dict(x,score={'status':'OK'})))
        self.assertEqual('carry',self.repair('wr:trend',rev_op_3m=None)['quality']['state'])
        self.assertNotIn('quality',self.row)

    def test_reject_wrong_period_and_expired(self):
        self.assertEqual('error',self.repair('wr:trend',revision_fy='2028E')['quality']['state'])
        self.assertEqual('error',self.repair(latest_q='2026Q4')['quality']['state'])
        self.row['quality']={'state':'carry','as_of':'2026-12-18','sessions':3}
        self.assertEqual('error',self.repair()['quality']['state'])

    def test_loss_yield_cannot_benefit_from_a_price_rise(self):
        pool={'book_yield':[-20,-10,-8,-6,-5,-1,2,15]}
        for value in (-10, -6, -1, 0):
            self.m.update(pbr=-10/value if value else 1,roe=-10 if value else 0,book_yield=value)
            out=f.score_item('x',self.m,'default',pool,pool)
            self.assertEqual(0,next(row[3] for row in out['detail'] if row[1]=='book_yield'))

    def test_hold_batch(self):
        self.assertFalse(f.batch_unsafe({'affected':49},984))
        self.assertTrue(f.batch_unsafe({'affected':50},984))

    def test_missing_is_not_a_failure(self):
        row={'metrics':{'has_consensus':False}}
        self.assertEqual({},f.restore_inputs({'x':row},{},date(2026,12,24)))
        self.assertNotIn('quality',row)


if __name__=='__main__':
    unittest.main()
