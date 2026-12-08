import sys,unittest,tempfile,json
from pathlib import Path
from unittest.mock import patch
import numpy as np
import pandas as pd

sys.path.insert(0,str(Path(__file__).resolve().parent))
from playbook import cash_adjusted_return,evaluate_trades,grade,generate_signals,attach_live_day
from inputs import decorate_core_quotes


class PlaybookTests(unittest.TestCase):
    def test_split_and_cash_distribution_are_not_double_counted(self):
        divs=pd.DataFrame([dict(symbol='SH588170',record_date='2026-06-03',cash_dividend_cny_per_share=.1)])
        splits=[dict(symbol='SH588170',effective_date='2026-06-05',new_shares_per_old_share=3.)]
        net,cash,ratio=cash_adjusted_return(100.,34.,'2026-06-01','2026-06-10','SH588170',divs,splits)
        self.assertEqual(ratio,3.);self.assertEqual(cash,.1)
        self.assertAlmostEqual(net,(102.*.999+.1)/(100.*1.001)-1)
    def test_close_stop_executes_at_next_open_with_two_side_fee(self):
        days=pd.bdate_range('2026-01-05',periods=7).strftime('%Y-%m-%d').tolist()
        data={k:np.full((7,1),v) for k,v in [('open',100.),('close',100.),('low',95.),('volume',100.),('upper',110.),('factor',1.)]}
        data['close'][1,0]=90.;data['open'][2,0]=92.
        with tempfile.TemporaryDirectory() as folder:
            local=Path(folder);path=local/'daily.npz';np.savez(path,days=days,symbols=['SH600000'],**data)
            class Toy:
                daily_path=path;calendar=days;_dates={d:i for i,d in enumerate(days)};_symbols={'SH600000':0}
            m=Toy();m.data=data
            pd.DataFrame(columns=['symbol','day','close']).to_parquet(local/'bars.parquet',index=False)
            pd.DataFrame(columns=['symbol','day','ma60_distance']).to_parquet(local/'asset_features.parquet',index=False)
            pd.DataFrame(columns=['symbol','record_date','cash_dividend_cny_per_share']).to_csv(local/'etf_dividends.csv',index=False)
            (local/'etf_splits.json').write_text('[]')
            signal=pd.DataFrame([dict(day=days[0],symbol='SH600000',pattern_id='ice-repair-firstboard',instrument_kind='stock',
                max_open_gap=.03,max_holding_sessions=5)])
            r=evaluate_trades(signal,m,{},local,end=days[-1]).iloc[0]
            self.assertEqual(r.entry_day,days[1]);self.assertEqual(r.exit_day,days[2]);self.assertEqual(r.status,'resolved')
            self.assertAlmostEqual(r.net_return,92.*.999/(100.*1.001)-1)
    def test_top_five_percent_cannot_make_a_bad_cell_usable(self):
        rows=[dict(day='2024-01-02',entry_day='2024-01-03',symbol=str(i),pattern_id='rule-j-goodprice',env_cell='修复|线上|有主线',
            instrument_kind='etf',band=None,status='resolved',net_return=.5 if i==19 else -.01) for i in range(20)]
        with tempfile.TemporaryDirectory() as folder:
            scores=grade(pd.DataFrame(rows),Path(folder))
            r=scores.loc[scores.split.eq('exam')&scores.pattern_id.eq('rule-j-goodprice')&scores.env_cell.eq('修复|线上|有主线')&scores.instrument_kind.eq('etf')].iloc[0]
            self.assertGreater(r.mean_net,0.);self.assertLess(r.trimmed_mean,0.);self.assertFalse(r.usable)
    def test_derived_core_limit_uses_tick_half_up(self):
        with tempfile.TemporaryDirectory() as folder:
            local=Path(folder);pd.DataFrame(columns=['symbol','ex_date','cash_dividend_cny_per_share']).to_csv(local/'etf_dividends.csv',index=False)
            (local/'etf_splits.json').write_text('[]')
            f=pd.DataFrame([dict(symbol='SH510300',day='2026-11-05',close=4.195,prev_close=4.175)])
            a=pd.DataFrame([dict(symbol='SH510300',day='2026-11-05',close_adj=4.195)])
            r=decorate_core_quotes(f,local,a).iloc[0]
            self.assertEqual(r.upper,4.593);self.assertEqual(r.lower,3.758);self.assertEqual(r.tick,.001)
    def test_catchup_does_not_require_a_mainline(self):
        days=pd.bdate_range('2026-01-05',periods=2).strftime('%Y-%m-%d').tolist()
        symbols=['SH600000','SH600001']
        env=pd.DataFrame([dict(day=d,cell='修复|线上|无主线',emotion='修复',source_observed_at=None) for d in days])
        industries=pd.DataFrame([dict(day=d,industry='C39',mainline=False) for d in days])
        class Toy:
            calendar=days;_dates={d:i for i,d in enumerate(days)};_symbols={s:i for i,s in enumerate(symbols)}
            def ready(self,d):return True
            def frame(self,d):
                return pd.DataFrame([dict(open=109.,high=110.,low=108.,close=110.,prev_close=100.,volume=100.,upper=110.,factor=1.,band=10,industry='C39'),
                    dict(open=100.,high=101.,low=99.,close=100.,prev_close=100.,volume=100.,upper=110.,factor=1.,band=10,industry='C39')],index=pd.Index(symbols,name='symbol'))
        m=Toy();m.symbols=symbols;m.data={'close':np.array([[110.,100.],[110.,100.]]),'volume':np.ones((2,2))*100,'factor':np.ones((2,2))}
        with tempfile.TemporaryDirectory() as folder:
            local=Path(folder);np.savez(local/'cap_panels.npz',days=days,symbols=symbols,free_share=np.array([[100.,50.],[100.,50.]]),total_share=np.ones((2,2))*1000.)
            def read(path):
                if str(path).endswith('labels.parquet'):return env
                if str(path).endswith('industry_daily.parquet'):return industries
                return pd.DataFrame(columns=['symbol','day'])
            with patch('playbook.pd.read_parquet',side_effect=read):f,_=generate_signals(m,local,only={'same-tier-catchup'})
            self.assertEqual(f.symbol.tolist(),['SH600001','SH600001'])
    def test_caps_align_when_live_symbols_are_missing_reordered_or_new(self):
        day='2026-11-06';symbols=['SH600000','SH600001','SH600002']
        env=pd.DataFrame([dict(day=day,cell='修复|线上|无主线',emotion='修复',source_observed_at=None)])
        industries=pd.DataFrame([dict(day=day,industry='C39',mainline=False)])
        rows=pd.DataFrame([dict(open=109.,high=110.,low=108.,close=110.,prev_close=100.,volume=100.,upper=110.,factor=1.,band=10,industry='C39'),
            dict(open=100.,high=101.,low=99.,close=100.,prev_close=100.,volume=100.,upper=110.,factor=1.,band=10,industry='C39'),
            dict(open=100.,high=101.,low=99.,close=100.,prev_close=100.,volume=100.,upper=110.,factor=1.,band=10,industry='C39')],
            index=pd.Index(['SH600000','SH600001','SH600003'],name='symbol'))
        class Toy:
            _dates={day:0};_symbols={s:i for i,s in enumerate(symbols)}
            def ready(self,d):return True
            def frame(self,d):return self.live
        m=Toy();m.symbols=symbols;m.data={'close':np.array([[110.,100.,100.]]),'volume':np.ones((1,3))*100,'factor':np.ones((1,3))}
        with tempfile.TemporaryDirectory() as folder:
            local=Path(folder)
            np.savez(local/'cap_panels.npz',days=[day],symbols=symbols,free_share=[[100.,50.,1000000.]],total_share=[[1000.,1000.,1000000.]])
            def read(path):
                if str(path).endswith('labels.parquet'):return env
                if str(path).endswith('industry_daily.parquet'):return industries
                return pd.DataFrame(columns=['symbol','day'])
            for visible in (['SH600000','SH600001'],['SH600001','SH600000'],['SH600001','SH600003','SH600000']):
                with self.subTest(visible=visible),patch('playbook.pd.read_parquet',side_effect=read):
                    m.live=rows.loc[visible]
                    f,_=generate_signals(m,local,only={'same-tier-catchup'})
                    self.assertEqual(f.symbol.tolist(),['SH600001'])

    def test_live_append_does_not_mutate_shared_market_bundle(self):
        shared={k:np.array([[1.]]) for k in ('open','high','low','close','upper','lower','volume','amount','factor')}
        class Toy:
            data=shared;days=['2026-11-05'];symbols=['SH600000'];_dates={'2026-11-05':0}
            calendar=['2026-11-05','2026-11-06']
            def ready(self,d):return True
            def frame(self,d):return pd.DataFrame([{k:2. for k in shared}],index=self.symbols)
        m=attach_live_day(Toy(),'2026-11-06')
        self.assertEqual(shared['close'].shape,(1,1));self.assertEqual(m.data['close'].shape,(2,1))
        self.assertEqual(attach_live_day(m,'2026-11-06').data['close'].shape,(2,1))

    def test_live_append_includes_intermediate_sessions_and_stops_at_cutoff(self):
        shared={k:np.array([[1.]]) for k in ('open','high','low','close','upper','lower','volume','amount','factor')}
        class Toy:
            data=shared;days=['2026-11-04'];symbols=['SH600000'];_dates={'2026-11-04':0}
            calendar=['2026-11-04','2026-11-05','2026-11-06','2026-11-09']
            def ready(self,d):return True
            def frame(self,d):
                return pd.DataFrame([{k:{'2026-11-05':2.,'2026-11-06':3.}[d] for k in shared}],index=self.symbols)
        m=attach_live_day(Toy(),'2026-11-06')
        np.testing.assert_array_equal(m.data['close'][:,0],[1.,2.,3.])
        self.assertEqual(m._dates,{'2026-11-04':0,'2026-11-05':1,'2026-11-06':2})
        self.assertEqual(shared['close'].shape,(1,1))
        self.assertEqual(attach_live_day(m,'2026-11-06').days,['2026-11-04','2026-11-05','2026-11-06'])
        missing=Toy();missing.ready=lambda d:d!='2026-11-05'
        with self.assertRaisesRegex(ValueError,'missing closed session.*2026-11-05'):
            attach_live_day(missing,'2026-11-06')
        self.assertIs(missing.data,shared)


if __name__=='__main__':unittest.main()
