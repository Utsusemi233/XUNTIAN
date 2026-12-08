"""Quarter boundaries and continuous buy-and-hold comparison, without new exams."""
from pathlib import Path
import json
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import pandas as pd

sys.path.insert(0,str(Path(__file__).resolve().parent))
from board_rolling import folds,quarter_rows,supplemental_keys,plans
from rolling_extension import extend_actions
from training_account import OriginalTrainingFees,Parameters


class RollingReportTests(unittest.TestCase):
    def test_historical_transfer_fee_reduction_uses_its_effective_session(self):
        model=OriginalTrainingFees()
        self.assertEqual(model.calculate('2022-04-28','BUY',10.,10000.)['transfer_fee'],2.)
        self.assertEqual(model.calculate('2022-04-29','BUY',10.,10000.)['transfer_fee'],1.)
        self.assertEqual(model.calculate('2022-04-29','SELL',10.,10000.)['stamp_tax'],100.)

    def test_no_retained_board_class_does_not_schedule_untradeable_quotes(self):
        candidates=[dict(card_id='board_relay',symbol='SH600001',signal_index=0,tag='test',
                         signal_mainline_state='启动',eligible_signal_close_plan=True),
                    dict(card_id='ordinary_tail',eligible_signal_close_plan=True)]
        b=dict(symbols=['SH600001'],topics=['test'],short_theme_leader=[[0]])
        import numpy as np
        b['short_theme_leader']=np.asarray(b['short_theme_leader'])
        p=Parameters(startup_confirmation=2,retreat_share_drop=.2,grid_source='v31')
        with patch('board_rolling.plans_for_five',return_value=(candidates,{})):
            result=plans(b,pd.DataFrame(),p,('2021-01-01','2023-12-31'),dict(version='selected',allowed_board_classes=[]))
        self.assertFalse(result[0]['eligible_signal_close_plan'])
        self.assertTrue(result[0]['prior_close_signal_eligible'])
        self.assertTrue(result[1]['eligible_signal_close_plan'])

    def test_calendar_extension_keeps_existing_dividend_claim_identity(self):
        old=dict(events=[dict(id=7,j=1,record=2,ex=3,cash=.1,bonus=0,pay=5,listing=3)])
        later=dict(id=0,j=2,record=8,ex=9,cash=.2,bonus=.1,pay=10,listing=10)
        earlier=dict(old['events'][0],id=1)
        updated=extend_actions(old,dict(events=[later,earlier],ambiguous_symbols=set()))
        self.assertEqual(updated['ex'][3][0]['id'],7)
        self.assertEqual(updated['records'][8][0]['id'],8)

    def test_native_supplement_requires_raw_price_support_and_receipt_time(self):
        with TemporaryDirectory() as temporary:
            path=Path(temporary)/'plan.json'
            path.write_text(json.dumps(dict(windows=[
                dict(symbol='SH600001',day='2026-01-05',local_attempt=dict(status='comparable_raw_window',observed_at='2026-11-07T09:00:00+08:00')),
                dict(symbol='SH600002',day='2026-01-05',local_attempt=dict(status='comparable_raw_window',observed_at='2026-11-07T10:00:00+08:00')),
                dict(symbol='SH600003',day='2026-01-05',local_attempt=dict(status='unresolved_basis',observed_at='2026-11-07T09:00:00+08:00')),
            ])),encoding='utf8')
            self.assertEqual(supplemental_keys([path],'2026-11-07T09:21:25+08:00'),{('SH600001','2026-01-05')})

    def test_training_stops_before_each_quarter(self):
        rows=list(folds('2024-04-09'))
        self.assertEqual([(r['train_start'],r['train_end'],r['test_start'],r['test_end']) for r in rows],
            [('2021-01-01','2023-12-31','2024-01-01','2024-03-31'),
             ('2021-04-01','2024-03-31','2024-04-01','2024-04-09')])

    def test_quarter_returns_keep_both_accounts_continuous(self):
        dates=['2024-01-02','2024-03-29','2024-04-01','2024-04-02']
        equity=pd.DataFrame(dict(day=dates,equity=[11e6,12e6,9e6,10e6]))
        benchmark=pd.DataFrame(dict(day=dates,equity=[10.5e6,11e6,10e6,12e6]))
        trades=pd.DataFrame(dict(day=['2024-01-02','2024-04-01'],side=['buy','sell']))
        windows=list(folds('2024-04-02'))
        for f in windows:f['selected']=dict(parameter_id='p00')
        rows=quarter_rows(equity,trades,windows,benchmark)
        self.assertAlmostEqual(rows[1]['net_return'],10/12-1)
        self.assertAlmostEqual(rows[1]['max_drawdown'],.25)
        self.assertAlmostEqual(rows[1]['benchmark_net_return'],12/11-1)
        self.assertAlmostEqual(rows[1]['excess_return'],10/12-12/11)
        self.assertEqual((rows[1]['buy_fills'],rows[1]['sell_fills']),(0,1))
        self.assertAlmostEqual((1+rows[0]['net_return'])*(1+rows[1]['net_return']),1.)

    def test_missing_control_day_cannot_be_a_quarter_comparison(self):
        equity=pd.DataFrame(dict(day=['2024-01-02','2024-01-03'],equity=[10e6,11e6]))
        benchmark=equity.iloc[:1]
        trades=pd.DataFrame(columns=['day','side'])
        windows=list(folds('2024-01-03'));windows[0]['selected']=dict(parameter_id='p00')
        with self.assertRaisesRegex(ValueError,'session mismatch'):
            quarter_rows(equity,trades,windows,benchmark)


if __name__=='__main__':unittest.main()
