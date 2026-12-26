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

    def test_no_double_earnings_yield(self):
        for key, model in f.MODELS.items():
            factors = [k for _,k,_ in model['items']]
            self.assertEqual(1, factors.count('fper'), key)
            self.assertNotIn('book_yield',factors)
            self.assertEqual(len(factors),len(set(factors)))
        self.assertEqual('NEG',f.metric_value_for_score('per',{'ttm_eps':-2})[0])

    def test_neutral_and_range(self):
        for key in f.MODELS:
            result = f.score_item('x',{},key,{},{})
            self.assertEqual((50,[0,100],100), (result['total'],result['range'],result['missing_weight']))
            self.assertEqual('INSUFFICIENT',result['status'])

    def test_youngone_uncovered_and_covered(self):
        metrics=dict(roe=11.69,roe_basis='2026Q3 TTM',uses_ttm_roe=True,ttm_eps=25652,
                     per=7.19,ttm_op_yoy=37.4,ttm_np_yoy=29.9,has_consensus=False)
        for market in ['KOSPI','KOSDAQ']:
            out=f.score_item('x',metrics,'holding',{},{})
            self.assertEqual(out['proxy_weight'],13)
            rows={r[1]:r for r in out['detail']}
            self.assertIn('per',rows)
            self.assertNotIn('fper',rows)
            self.assertAlmostEqual(rows['ttm_op_yoy'][3],3.99,delta=.01)
            self.assertIn('컨센서스 없음',f.top20_eligibility(dict(market=market,metrics=metrics,score=out,marketcap=5e11)))
        metrics.update(roe=12,roe_basis='2026E',uses_ttm_roe=False,has_consensus=True,
                       eps_growth_fwd=5,op_growth_fwd=11,fper=9)
        out=f.score_item('x',metrics,'holding',{},{})
        self.assertEqual(out['proxy_weight'],0)
        self.assertIn('fper',[r[1] for r in out['detail']])
        self.assertNotIn('per',[r[1] for r in out['detail']])

    def test_explicit_roe_only(self):
        x=dict(metrics=dict(roe=12.83,roe_basis='2025A',latest_q='2026Q3',has_consensus=False,
                            pbr=.7,ttm_eps=25652),price=184400,quarters=[dict(p='2026Q3')])
        f.derive_actuals(x,{},None,{},date(2026,12,24))
        self.assertIsNone(x['metrics']['roe'])
        x['metrics']['quarter_roe']=11.69
        f.derive_actuals(x,{},None,{},date(2026,12,24))
        self.assertEqual(11.69,x['metrics']['roe'])
        self.assertEqual('2026Q3 TTM',x['metrics']['roe_basis'])
        self.assertAlmostEqual(7.19,x['metrics']['per'],delta=.01)
        x['metrics']['ttm_eps']=None
        f.derive_actuals(x,{},None,{},date(2026,12,24))
        self.assertIsNone(x['metrics']['per'])

    def test_quarter_rollover_and_gaps(self):
        labels=['2024Q4','2025Q1','2025Q2','2025Q3','2025Q4','2026Q1','2026Q2','2026Q3']
        seed=dict(filed='2026-11-16',basis='IFRS연결',rows=[[k,100,20,10] for k in labels])
        qs=dict(periods=['2025/09','2025/12','2026/03','2026/06','2026/09'],basis='IFRS연결',
                fetched_at='2026-12-24',rows={'rev':[100]*5,'op':[20]*5,'np':[10]*5})
        def check(src,initial,when=date(2026,12,24),q='2026Q3',old=None):
            x=dict(metrics=dict(latest_q=q),quarters=[dict(p=q)])
            f.derive_actuals(x,old or {},src,initial,when)
            return x
        a=check(qs,seed)
        self.assertEqual(0,a['metrics']['ttm_op_yoy'])
        invalid_rows=dict(qs['rows'],op=[1000]*5)
        for missing in [dict(qs,basis='',rows=invalid_rows),dict(qs,fetched_at='bad-date',rows=invalid_rows),
                        dict(qs,fetched_at='2026-12-26',basis='IFRS별도',rows=invalid_rows)]:
            self.assertEqual(a['actual_history'],check(missing,{},old=a)['actual_history'])
        self.assertIsNone(check(dict(qs,basis='IFRS별도'),{},old=a)['metrics']['ttm_op_yoy'])
        self.assertIsNone(check(qs,seed,q='2026Q3(08)')['metrics']['ttm_op_yoy'])
        for bad in [dict(seed,basis='IFRS별도'),dict(seed,filed='2026-12-25'),dict(seed,rows=seed['rows'][1:])]:
            self.assertIsNone(check(qs,bad)['metrics']['ttm_op_yoy'])
        b=copy.deepcopy(seed); b['rows'][3][2]=200
        self.assertIsNone(check(qs,b)['metrics']['ttm_op_yoy'])
        b=copy.deepcopy(seed); b['rows'][0][2]=-100
        self.assertIsNone(check(qs,b)['metrics']['ttm_op_yoy'])
        newer=copy.deepcopy(qs); newer['periods']=qs['periods'][1:]+['2026/12']
        newer['rows']['op'][-1]=40
        b=check(newer,{},date(2027,3,30),'2026Q4',a)
        self.assertAlmostEqual(25,b['metrics']['ttm_op_yoy'])
        self.assertEqual(8,len(b['actual_history']['rows']))
        self.assertIsNone(check(newer,{},date(2027,3,30),'2026Q4')['metrics']['ttm_op_yoy'])

    def test_hold_batch(self):
        self.assertFalse(f.batch_unsafe({'affected':49},984))
        self.assertTrue(f.batch_unsafe({'affected':50},984))

    def test_missing_is_not_a_failure(self):
        row={'metrics':{'has_consensus':False}}
        self.assertEqual({},f.restore_inputs({'x':row},{},date(2026,12,24)))
        self.assertNotIn('quality',row)


class SectorTests(unittest.TestCase):
    def make(self, n=6):
        return [dict(code=str(i).zfill(6), name=f'Test{i}', marketcap=1000,
                     metrics=dict(fy0='2026E', fper=10, pbr=1.5, norm_per=12,
                                  fwd_basis='12M Fwd (2026E 2% · 2027E 98%)',
                                  peg_basis='다음 12개월(2027E 2% · 2028E 98%) / 선행 12개월',
                                  peg_growth_raw=20, revision_3m=5, revision_1m=0, sales_cagr3=5),
                     annual=[dict(p=f'{2026+j}E',op=v) for j,v in enumerate((100,120,140))],
                     score=dict(status='OK', total=66)) for i in range(n)]

    def rank(self, items, sectors=None):
        by_code = {x['code']:x for x in items}
        if sectors is None:
            sectors = [dict(key='test',label='test',codes=list(by_code))]
        return f.build_sector_rank(by_code, sectors, {}, '2026-12-24')['rows']

    def test_actual_counts_and_invalid_multiples(self):
        a = self.make(12)
        for it in a[1:]:
            it['metrics']['fper'] = None
        for it,val in zip(a[1:], (0,-1,float('nan'),float('inf'))):
            it['metrics']['fper'] = val
        a[-1]['marketcap'] = 0
        a[-1]['metrics']['fper'] = 1
        r = self.rank(a)[0]
        self.assertEqual((10,1,'thin'), (r['agg_pe'],r['factors']['val1']['n'],r['factors']['val1']['status']))
        self.assertEqual('제한',r['reliability'])
        self.assertEqual('missing',r['factors']['val2']['status'])

    def test_matched_periods_cap_weighted_earnings(self):
        a = self.make(7)
        a[0]['metrics'].update(fper=5, peg_growth_raw=80)
        a[3]['metrics']['fwd_basis'] = '2027E'
        a[4]['metrics']['peg_growth_raw'] = None
        a[5]['metrics']['fper'] = None
        a[6]['metrics']['peg_basis'] = '다음 12개월(근사)'
        r = self.rank(a)[0]
        self.assertEqual((6,3), (r['n_pe'],r['n_peg']))
        self.assertAlmostEqual(7.5,r['peg_pe'])
        self.assertAlmostEqual(50,r['peg_growth'])
        self.assertAlmostEqual(.15,r['peg'])
        self.assertEqual(3,r['factors']['val2']['n'])

    def test_turnaround_is_not_nonpositive_growth(self):
        a = self.make(12)
        for it in a:
            it['metrics']['peg_growth_raw'] = 0
        for it in a[:6]:
            it['annual'][0]['op'] = -1
        sectors = [dict(key=k,label=k,codes=[x['code'] for x in b]) for k,b in [('gain',a[:6]),('flat',a[6:])]]
        r = {x['key']:x for x in self.rank(a, sectors)}
        self.assertEqual('흑자전환 기대', r['gain']['cycle'])
        self.assertEqual('turnaround', r['gain']['peg_status'])
        self.assertEqual(5, r['gain']['factors']['val2']['pts'])
        self.assertEqual(7.5, r['gain']['factors']['growth1']['pts'])
        self.assertEqual('nonpositive', r['flat']['peg_status'])
        self.assertEqual(1, r['flat']['factors']['val2']['pts'])

    def test_absent_data_is_neutral(self):
        r = self.rank([])[0]
        self.assertEqual((50,0,'제한'), (r['score'],r['coverage_pct'],r['reliability']))
        self.assertTrue(all(x['pts']==x['max']/2 for x in r['factors'].values()))
        self.assertIsNone(r['concentration'])

    def test_cyclical_uses_its_own_samples(self):
        a = self.make()
        a[0]['metrics']['pbr'] = None
        for it in a[2:]:
            it['metrics']['norm_per'] = -1
        r = self.rank(a, [dict(key='semi_memory_ai',label='test',codes=[x['code'] for x in a])])[0]
        self.assertTrue(r['cyclical'])
        self.assertEqual([5,2], [r['factors'][k]['n'] for k in ('val1','val2')])
        self.assertEqual(12, r['factors']['val2']['value'])

    def test_contribution_excludes_both_years(self):
        a = self.make(3)
        a[0]['annual'][1]['op'] = 340
        lead = self.rank(a)[0]['concentration']
        self.assertEqual(a[0]['code'],lead['code'])
        self.assertTrue(lead['warning'])
        self.assertAlmostEqual(240/280*100,lead['share_pct'])
        self.assertAlmostEqual(20,lead['ex_growth'])
        self.assertIsNone(self.rank(a[:1])[0]['concentration']['ex_growth'])

    def test_coverage_does_not_change_existing_weights(self):
        a = self.make()
        r = self.rank(a)[0]
        self.assertEqual((100,'높음'),(r['coverage_pct'],r['reliability']))
        self.assertEqual([20,10,15,10,10,10,15,10],[t['max'] for t in r['factors'].values()])
        a[0]['quality'] = {'state':'error'}
        r = self.rank(a)[0]
        self.assertEqual((83.3,'보통'),(r['coverage_pct'],r['reliability']))

    def test_raw_rank_not_overwritten_by_diversification(self):
        a = self.make()
        keys = list(f.SEMI_CHAIN) + ['zz'+str(i) for i in range(10)]
        sectors = [dict(key=k,label=k,codes=[x['code'] for x in a]) for k in keys]
        rows = self.rank(a, sectors)
        self.assertEqual(list(range(1,17)),[x['rank'] for x in rows])
        self.assertEqual(list(range(1,11)),[r['top10_rank'] for r in rows if r['top10_rank']])
        self.assertEqual(3,sum(1 for r in rows if r['semi_chain'] and r['top10_rank']))
        self.assertEqual(3,sum(1 for r in rows if r['capped']))

    def test_return_series_display_only(self):
        a = self.make()
        scores = self.rank(a)[0]
        prices = dict(items={x['code']:dict(rows=[dict(close=i+1) for i in range(61)]) for x in a})
        rows = f.build_sector_rank({x['code']:x for x in a}, [dict(key='test',label='test',codes=[x['code'] for x in a])],prices,'2026-12-24')['rows']
        self.assertEqual(scores['score'],rows[0]['score'])
        self.assertIsNotNone(rows[0]['r60'])


if __name__=='__main__':
    unittest.main()
