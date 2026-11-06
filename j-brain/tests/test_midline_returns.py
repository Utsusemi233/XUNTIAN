"""Only settlement/return arithmetic for the offline #18-1 study."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from midline_study import next_open,window_end,net_return,month_interval,evaluate,classify,provider_etf_bar


class ReturnTests(unittest.TestCase):
    def test_next_open_respects_actual_statement_and_holiday(self):
        days=['2026-09-24','2026-09-28','2026-09-29']
        self.assertEqual(next_open('2026-09-24T09:29:59+08:00',days),'2026-09-24')
        self.assertEqual(next_open('2026-09-24T09:30:00+08:00',days),'2026-09-28')
        self.assertEqual(next_open('2026-09-27T20:00:00+08:00',days),'2026-09-28')

    def test_twentieth_close_counts_entry_as_first_session(self):
        days=[f'2026-01-{i:02d}' for i in range(1,32)]
        self.assertEqual(window_end(days[2],20,days),days[21])
        self.assertIsNone(window_end(days[2],60,days))

    def test_roundtrip_fee_and_like_for_like_peer_cost(self):
        self.assertAlmostEqual(net_return(100,110),.098)
        self.assertAlmostEqual(net_return(100,110)-net_return(100,107),.03)
        self.assertEqual(net_return(None,None,False),0.)

    def test_insufficient_settlement_months_do_not_make_point_interval(self):
        rows=[{'end_day':'2026-10-01','excess':.1},{'end_day':'2026-10-02','excess':-.2}]
        result=month_interval(rows,'excess')
        self.assertEqual(result['months'],1)
        self.assertIsNone(result['ci95'])

    def test_pending_window_is_not_valued_early(self):
        from datetime import date,timedelta
        days=[(date(2026,1,1)+timedelta(days=i)).isoformat() for i in range(70)]
        class Market:
            last=days[25]
            index={d:{'open':100.,'close':103.} for d in days[:26]}
            calls=[]
            def bar(self,symbol,day):
                self.calls.append(day)
                if day>self.last:raise AssertionError('future bar read')
                return {'open':100.,'close':110.}
        market=Market()
        signal={'symbol':'SH588170','kind':'ETF','entry_day':days[0],'source_at':'2025-12-31T20:00:00+08:00','refs':['toy']}
        rows,_=evaluate([signal],market,days)
        self.assertEqual(rows[0]['status'],'ok')
        self.assertAlmostEqual(rows[0]['index_excess'],.068)
        self.assertEqual(rows[1]['status'],'未到期')
        self.assertIsNone(rows[1]['stock_net'])
        self.assertEqual(len(market.calls),2)

    def test_one_buy_with_two_group_sources_is_not_two_trades(self):
        native={f'{g}:1':{'gid':g,'id':'1','time':'2026-09-08T02:00:00Z','text':'本人中线加仓AAA'} for g in ('a','b')}
        action={'ref':'toy:1','stock':'AAA','code':'SH688001','action':'buy','quote':'本人中线加仓AAA',
                'source_ids':['a:1','b:1']}
        reviewed={'toy:1':{'family':'中线持仓','reason':'toy','self_buy':True,'symbol':'SH688001',
                          'execution_source_ids':['a:1']}}
        rows=classify([action],reviewed,native)
        self.assertIsNone(rows[0]['duplicate_of'])
        self.assertTrue(rows[0]['self_buy'])

    def test_etf_adjusted_ratio_avoids_split_price_jump(self):
        bar=provider_etf_bar({'open':3.,'close':1.,'open_adj':1.,'close_adj':1.})
        self.assertAlmostEqual(net_return(bar['open'],bar['close']),-.002)
        self.assertEqual(bar['unadjusted_open'],3.)


if __name__=='__main__':unittest.main()
