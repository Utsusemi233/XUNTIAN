"""Production auction receipts, branch recognition and the next evening's input."""
from datetime import datetime
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase

from trader import auction_capture as auction, intraday, screenplay


DAY='2026-11-09'
SYMBOL='SH600001'


def at(clock):
    return datetime.fromisoformat(DAY+'T'+clock+'+08:00')


def quote(**changes):
    return dict(dict(symbol=SYMBOL,last_price='10.5',open='10.5',previous_close=10,
        volume_raw='1000',amount_raw='10500',supplier_time=at('09:25:00').isoformat(),
        received_at=at('09:25:04').isoformat()),**changes)


class ProductionAuction(TestCase):
    def test_only_executed_opening_snapshot_is_admitted(self):
        for changes in (dict(amount_raw=0),dict(volume_raw=0),dict(amount_raw=10400),
                        dict(open=10),dict(supplier_time=at('09:24:59').isoformat()),
                        dict(received_at=at('09:30:00').isoformat()),dict(symbol='SH000300')):
            self.assertIsNone(auction.native_result(quote(**changes),DAY,'sina','test',at('10:00:00')))
        fields=['']*36
        for key,value in {2:'510300',3:'4.2',4:'4',5:'4.2',6:'10',30:'20261109092500',35:'4.2/10/4200'}.items():
            fields[key]=value
        row=auction.tencent_row('SH510300',fields,at('09:25:06'))
        result=auction.native_result(row,DAY,'tencent','test',at('09:26:00'))
        self.assertEqual((result['amount_yuan'],result['volume_shares']),(4200,1000))

    def test_receipt_to_shared_matcher_and_reconciliation(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp);pack=root/DAY/'live_market'/'20261109T092502000000+0800'
            pack.mkdir(parents=True);(pack/'rows.json').write_text(json.dumps([quote()]),encoding='utf8')
            entry=dict(kind='quotes',data_file='rows.json',provider='sina',available_at=at('09:25:05').isoformat())
            (pack/'manifest.json').write_text(json.dumps(dict(entries=[entry])),encoding='utf8')
            def read(clock):
                return auction.archive(DAY,[SYMBOL,'SZ000001'],at(clock),root,source_root=root)
            self.assertFalse(read('09:25:01')['rows'])
            report=read('09:25:06')
            self.assertEqual(report['missing'],['SZ000001'])
            event=report['rows'][SYMBOL]
            branch=dict(id='S1',recognition=[dict(at='09:25',until='09:25',symbol=SYMBOL,conditions=[
                dict(field='auction_amount_yuan',op='eq',value=10500),dict(field='auction_gap_pct',op='gt',value=.04)])],
                invalidations=[],actions=[])
            state=dict(orders=[],screenplay_log=[],screenplay_plan=dict(id='test',day=DAY,scenarios=[branch]))
            trades,_=intraday.match_book(SimpleNamespace(calendar=[DAY]),None,state,[event],at('09:25:06'))
            self.assertEqual(trades,[])
            self.assertTrue(state['screenplay_branch_state']['S1']['activated'])
            self.assertEqual(state['screenplay_log'][0]['at'],at('09:25:06').isoformat())
            self.assertEqual(read('15:01:00')['rows'][SYMBOL],event)
            brief=screenplay.reconciliation_brief(dict(plan_id='test',execution={},auction_0925=report))
            self.assertEqual(brief['auction_0925']['rows'],[[SYMBOL,10.5,10500]])
