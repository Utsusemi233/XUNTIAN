"""Run a disconnected ETF through the evening gate and the isolated paper publisher."""
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch
import json
import sys

from trader import decisions, evening, run
from trader.test_policy29 import context, stock


class EveningQuoteGaps(TestCase):
    def test_sunday_recovers_friday_with_missing_core_and_records_balance_block(self):
        day='2026-11-13';at=datetime.fromisoformat('2026-11-15T18:00:00+08:00')
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            def step(script,*args,**kwargs):
                if script==root/'run.py':
                    self.assertIn(day,args)
                    return dict(exit=1,result=dict(status='failed',error='MiMo账户余额不足（HTTP 402）'))
                return dict(exit=0,result=dict(status='ok'))
            with patch.object(evening,'HERE',root),patch.object(evening,'current_day',return_value='2026-11-12'), \
                    patch.object(evening,'model_state',return_value=None),patch.object(evening,'ensure_topic_packet'), \
                    patch.object(evening,'step',step),patch.object(evening,'datetime',wraps=datetime) as clock:
                clock.now.return_value=at
                self.assertEqual(evening.main()['status'],'等充值')
            receipt=json.loads((root/'journal'/f'{day}-evening-inputs.json').read_text('utf8'))
            self.assertEqual((receipt['status'],receipt['core_status']),('等充值','current_core_not_published'))
            self.assertLess(at,run.decision_window(day)[1])

    def test_same_publisher_and_mismatched_close_cannot_confirm(self):
        import sys
        from requests import ConnectionError
        sys.path.insert(0,str(evening.WORK/'tournament/midline19'))
        try:import closing_sources as providers
        finally:sys.path.pop(0)
        def row(close):return dict(day='2026-11-12',symbol='SH510300',open=4.,high=4.2,low=4.,
                                   close=close,volume=100,amount=400,source='fixture')
        primary=lambda:dict(source='em',rows=[row(4.114)])
        with patch.object(providers,'snapshot',side_effect=[row(4.116),ConnectionError()]), \
             patch.object(providers,'east_snapshot',return_value=row(4.114)) as same, \
             patch.object(providers,'tushare',side_effect=ConnectionError()):
            with self.assertRaisesRegex(ValueError,'两个一致'):providers.confirmed('SH510300','2026-11-12',True,primary)
        same.assert_not_called()

    def test_scheduled_quote_retries_end_with_one_oclock_check(self):
        day='2026-11-12'
        from datetime import timedelta
        from types import SimpleNamespace
        def failed():
            saved.append(now[0].strftime('%H:%M'))
            return dict(status='trader_market_not_ready',day=day,market=dict(result=dict(status='required_quotes_missing')))
        now=[datetime.fromisoformat(day+'T21:05:00+08:00')];saved=[]
        with TemporaryDirectory() as tmp:
            root=Path(tmp);(root/'journal').mkdir()
            report=root/'journal'/(day+'-evening-inputs.json');report.write_text('{}')
            with patch.object(evening,'HERE',root),patch.object(evening,'main',failed),patch.object(evening,'datetime',wraps=datetime) as clock, \
                    patch.object(evening.time,'sleep',side_effect=lambda seconds:now.__setitem__(0,now[0]+timedelta(seconds=seconds))), \
                    patch.object(evening.subprocess,'run',return_value=SimpleNamespace(returncode=0)):
                clock.now.side_effect=lambda tz:now[0]
                evening.scheduled()
            retries=json.loads(report.read_text('utf8'))['market_retries']
            self.assertEqual(saved,['21:05','21:35','22:05','22:35','23:05','23:35','00:05','00:35','01:00'])
            self.assertEqual([r['status'] for r in retries],['retry_scheduled']*8+['alarm'])

    def test_primary_outage_publishes_using_two_independent_closes(self):
        from requests import ConnectionError
        import pandas as pd
        sys.path.insert(0,str(evening.WORK/'tournament/midline19'))
        try:import daily_support as market
        finally:sys.path.pop(0)
        day='2026-11-12';at=datetime.fromisoformat(day+'T21:35:00+08:00')
        with TemporaryDirectory() as tmp:
            root=Path(tmp);journal=root/'journal'
            assets={'SH000300':dict(tradable=False),'SZ399006':dict(tradable=False),'SH510300':dict(tradable=True)}
            price=dict(open=10.,high=11.,low=9.,close=10.,close_adj=10.,volume=100.,amount=1000.)
            bars=pd.DataFrame([dict(symbol=s,day='2026-11-11',observed_at=at.isoformat(),**price) for s in assets])
            bars.to_parquet(root/'bars.parquet');bars.tail(1).to_parquet(root/'etf_daily.parquet')
            pd.DataFrame(dict(symbol=list(assets))).to_csv(root/'price_coverage.csv',index=False)
            (root/'calendars').mkdir();(root/'calendars/day_future.txt').write_text('2026-11-11\n'+day)
            def quote(symbol,day,*args):return dict(price,symbol=symbol,day=day,source='fixture')
            ledger=run.ledger_for(root/'paper.sqlite',True);run.initialize(ledger,at)
            ctx=dict(context(),day=day,missing=[],industry_benchmark_actions=[],account=ledger.snapshot(run.MODEL_BOOK))
            answer=decisions.validate(dict(actions=[stock()],diary=['一','二','三'],yesterday_reflection='测试'),ctx)
            answer['made_at']=at.isoformat()
            def step(script,*args,**kwargs):
                if script==evening.WORK/'tournament/midline19/daily_support.py':result=market.closing_quotes(day,None,[])
                elif script==root/'run.py':result=run.finish(ledger,ctx,answer,{'version':'fixture'},journal)
                else:result={'status':'ok'}
                return dict(exit=0,result=result)
            from contextlib import ExitStack
            with ExitStack() as stack:
                for obj,name,new in ((market,'LOCAL',root),(market,'PROVIDER',root),(market,'TARGETS',assets),
                    (market,'fetch_prices',Mock(side_effect=ConnectionError())),(market.time,'sleep',Mock()),
                    (market.closing_sources,'snapshot',quote),(market.closing_sources,'east_snapshot',Mock(side_effect=ConnectionError())),
                    (market.closing_sources,'tushare',quote),(market.closing_sources,'qfq',lambda s,d:dict(
                        observed_at=at.isoformat(),source='fixture-qfq',rows=[quote(s,d)])),
                    (market,'decorate_core_quotes',lambda f:f),(evening,'HERE',root),(evening,'step',step),
                    (evening,'current_day',lambda t:day)):
                    stack.enter_context(patch.object(obj,name,new))
                clock=stack.enter_context(patch.object(evening,'datetime',wraps=datetime));clock.now.return_value=at
                result=evening.main()
            self.assertEqual(result['status'],'decision_queued')
            self.assertEqual(result['decision']['result']['execute_day'],'2026-11-13')
            self.assertTrue(Path(result['decision']['result']['daily_plan']['markdown']).is_file())
            quotes=json.loads((journal/(day+'-evening-inputs.json')).read_text('utf8'))['steps']['market']['result']['quote_sources']
            self.assertEqual({s:row['pair'] for s,row in quotes.items()},{s:['tencent','tushare'] for s in assets})

    def test_etf_disconnect_retries_and_publishes(self):
        import pandas as pd
        from requests import ConnectionError
        sys.path.insert(0,str(evening.WORK/'tournament/midline19'))
        try:import daily_support as market
        finally:sys.path.pop(0)
        day='2026-11-11';at=datetime.fromisoformat(day+'T22:15:00+08:00')
        with TemporaryDirectory() as tmp:
            root=Path(tmp);journal=root/'journal'
            assets={'SH000300':{'tradable':False},'SZ399006':{'tradable':False},'SH588200':{'tradable':True}}
            rows=[dict(symbol=s,day=day if s!='SH588200' else '2026-11-10',open=1.,high=1.,low=1.,close=1.,
                       close_adj=1.,volume=100,amount=100,observed_at=at.isoformat()) for s in assets]
            bars=pd.DataFrame(rows);bars.to_parquet(root/'bars.parquet')
            bars.tail(1).to_parquet(root/'etf_daily.parquet')
            pd.DataFrame({'symbol':list(assets)}).to_csv(root/'price_coverage.csv',index=False)
            (root/'calendars').mkdir();(root/'calendars/day_future.txt').write_text('2026-11-10\n'+day)
            ledger=run.ledger_for(root/'paper.sqlite',True);run.initialize(ledger,at)
            ctx=dict(context(),day=day,missing=[],industry_benchmark_actions=[],account=ledger.snapshot(run.MODEL_BOOK))
            answer=decisions.validate(dict(actions=[stock()],diary=['一','二','三'],yesterday_reflection='测试'),ctx)
            answer['made_at']=at.isoformat()
            def step(script,*args,**kwargs):
                if script==evening.WORK/'tournament/midline19/daily_support.py':
                    result=market.closing_quotes(day,None,[])
                elif script==root/'run.py':
                    result=run.finish(ledger,ctx,answer,{'version':'fixture'},journal)
                else:result={'status':'ok'}
                return dict(exit=0,result=result)
            with patch.object(market,'LOCAL',root),patch.object(market,'PROVIDER',root),patch.object(market,'TARGETS',assets), \
                    patch.object(market,'fetch_prices',side_effect=ConnectionError('offline')) as fetch, \
                    patch.object(market.time,'sleep') as backoff,patch.object(market,'decorate_core_quotes',side_effect=lambda f:f), \
                    patch.object(evening,'HERE',root),patch.object(evening,'current_day',return_value=day), \
                    patch.object(evening,'datetime',wraps=datetime) as clock,patch.object(evening,'step',side_effect=step):
                clock.now.return_value=at
                result=evening.main()
            self.assertEqual(fetch.call_count,8)
            self.assertEqual([c.args[0] for c in backoff.call_args_list],[1,2,4]*2)
            self.assertEqual(result['status'],'decision_queued')
            signed=result['decision']['result']
            self.assertEqual(signed['execute_day'],'2026-11-12')
            self.assertTrue(Path(signed['daily_plan']['markdown']).is_file())
            gaps=json.loads((journal/(day+'-evening-inputs.json')).read_text('utf8'))['steps']['market']['result']['errors']
            self.assertEqual(set(gaps),{'SH588200','SH588200_qfq'})
            for symbol in ('SH000300','SZ399006','SH588200'):
                with patch.object(market,'prices',return_value=dict(status='partial',errors={symbol:'offline'})):
                    self.assertEqual(market.closing_quotes(day,Mock(),['SH588200'])['fatal'],[symbol])
