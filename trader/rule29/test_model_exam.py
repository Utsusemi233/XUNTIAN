from copy import deepcopy
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import json
import unittest
import numpy as np
import pandas as pd
from model_exam import ModelAccount
import training_account
from training_account import iso,TZ


def bundle():
    days=list(pd.bdate_range('2023-12-01','2024-01-03').strftime('%Y-%m-%d'))
    days.remove('2024-01-01');n=len(days);symbols=[f'SH60000{i}' for i in range(1,7)]
    data={k:np.full((n,6),v) for k,v in dict(open=10.,close=10.,high=10.02,low=9.98,upper=11.,lower=9.,factor=1.,amount=1e9).items()}
    return dict(days=days,execution_calendar=days+['2024-01-04'],symbols=symbols,data=data,topics=['fixture'],
        ma5=np.full((n,6),10.),ma10=np.full((n,6),10.),height=np.zeros((n,6)),volume_ratio=np.ones(n),
        short_theme_rank=np.ones((n,1)),short_theme_leader=np.zeros((n,1)),revision_state=np.full((4,n,1),2),
        corporate=dict(ex={},records={},events=[],ambiguous_symbols=set()))


class Input:
    def __init__(self,b,cutoff):self.b=b;self.topics={'fixture':0};self.latest={};self.packets={};self.aliases={};self.topic_aliases={}
    def build(self,s,state,nextday,review):
        assets={f'ASSET_{i+1:04}':a for i,a in enumerate(self.b['symbols'])};ids={v:k for k,v in assets.items()}
        self.latest={a:(s,['fixture']) for a in self.b['symbols']}
        return dict(holdings=[dict(symbol=ids[l['symbol']],sleeve=l['sleeve']) for l in state['lots']]),dict(
            assets=assets,themes={'THEME_0001':'fixture'},scales={a:np.float64(10.) for a in assets.values()},
            candidate_symbols=list(assets.values()),source_mode='blind',pair=0,alias_assets=ids,alias_themes={'fixture':'THEME_0001'})


class Tape:
    def __init__(self,b):self.b=b;self.audit=[]
    def read(self,symbol,t):
        day=self.b['days'][t];rows=[]
        for minute in (31,32,33):
            end=pd.Timestamp(iso(day,f'09:{minute}'))
            rows.append(dict(timestamp=end,bar_start=end-pd.Timedelta(minutes=1),open=10.,close=10.,high=10.02,low=9.98,
                input_valid=True,can_match=True,volume_native=20000.,volume_shares=2e6,amount_yuan=2e7,interval_minutes=1))
        f=pd.DataFrame(rows);score=f.assign(volume_native=f.volume_shares)
        self.audit.append(dict(symbol=symbol,day=day,native_rows=len(f),status='fixture'))
        return f,dict(buy=score.copy(),sell=score.copy())


def call(root,identity,system,payload,**kw):
    def clause(op,value):return [dict(at='09:31',until='15:00',symbol='ASSET_0001',conditions=[dict(field='price',op=op,value=value)])]
    def buy(i):return [f'ASSET_{i:04}','short','buy','低吸套利' if i==1 else '尾盘买/低吸套利',.05,'THEME_0001','09:31','15:00',100.,[],'fixture','下一日按持仓剧本卖']
    indices=range(1,4) if identity.startswith('2024-01-02') else range(4,7)
    holdings=[]
    for h in payload['holdings']:
        sell=[h['symbol'],'medium','reduce',0.,'THEME_0001','09:31','15:00',99.9,[],'次晨计划卖','原持仓卖法']
        add=dict(symbol=h['symbol'],sleeve='medium',action='add',target_weight=.15,reason='盈利后验证加仓',execution=dict(type='limit',start='09:31',end='15:00',limit_price=110.,when=[],basis='fixture'))
        hold=dict(symbol=h['symbol'],sleeve='short',action='hold',target_weight=0.,reason='观察不动',execution=dict(type='limit',start='09:31',end='15:00',limit_price=0.,when=[],basis='fixture'))
        holdings.append(dict(h,sleeve='medium',expected=dict(recognition=clause('gte',90),actions=[sell]),
            better=dict(recognition=clause('gt',110),actions=[add]),worse=dict(recognition=clause('lt',90),actions=[hold])))
    answer=dict(story=[dict(fact='已知收盘',inference='两种可能')],bullish=['一','二'],bearish=['一','二'],stance='按条件做',
        scenarios=[dict(id='S1',probability=60,premise='强',recognition=clause('gte',90),invalidations=clause('lt',50),actions=[buy(i) for i in indices]),
            dict(id='S2',probability=40,premise='弱',recognition=clause('lt',90),invalidations=clause('gte',90),actions=[buy(i) for i in indices])],
        holding_branches=holdings,unmatched=dict(plan='重新判断',buy_when='出现新证据'),revision_reason='首版',
        yesterday_review=dict(actual_scenario='S1',recognition_verdict='成立',basis='fixture',execution_verdict='以账目为准'))
    return answer,dict(model='mimo-v2.6-pro',usage={},input_bytes=100)


class AccountTests(unittest.TestCase):
    def test_known_open_is_inside_cumulative_high_low_when_first_minute_is_missing(self):
        old=training_account.BOOK
        try:
            for opening in (10.02,9.98):
                with TemporaryDirectory() as tmp:
                    b=bundle();t=b['days'].index('2024-01-02');b['data']['open'][t,0]=opening
                    a=ModelAccount(b,Path(tmp),datetime.now(TZ),end='2024-01-03',call=call,input_factory=Input)
                    a.open();a.plan(t-1,'2024-01-02');a.day_open(t)
                    at=iso('2024-01-02','09:32')
                    row=dict(input_valid=True,can_match=True,volume_native=100.,close=10.,open=10.,high=10.01,low=9.99,
                        bar_start=pd.Timestamp(iso('2024-01-02','09:31')),volume_shares=10000.,amount_yuan=100000.)
                    a.observe(t,at,[(b['symbols'][0],row)])
                    event=a.observed[b['symbols'][0]]
                    self.assertGreaterEqual(event['high'],event['open']);self.assertLessEqual(event['low'],event['open'])
                    if a.cm is not None:a.cm.__exit__(None,None,None);a.cm=None
        finally:training_account.BOOK=old

    def test_intraday_current_time_placeholder_uses_actual_revision_clock(self):
        old=training_account.BOOK
        def current(root,identity,system,payload,**kw):
            if 'point' not in payload:return call(root,identity,system,payload,**kw)
            def clause(op):return [dict(at='当前时刻',until='15:00',symbol='ASSET_0001',conditions=[dict(field='price',op=op,value=100.)])]
            return dict(scenarios=[dict(id='S1',probability=60,premise='强',recognition=clause('gte'),invalidations=clause('lt')),
                dict(id='S2',probability=40,premise='弱',recognition=clause('lt'),invalidations=clause('gte'))],revision_reason='仅按当前输入'),dict(model='mimo-v2.6-pro',usage={},input_bytes=100)
        try:
            with TemporaryDirectory() as tmp:
                b=bundle();account=ModelAccount(b,Path(tmp),datetime.now(TZ),end='2024-01-03',call=current,input_factory=Input)
                account.open();t=b['days'].index('2024-01-02');account.plan(t-1,'2024-01-02')
                original=[deepcopy(x['actions']) for x in account.model_plan['scenarios']]
                account.revision(t,iso('2024-01-02','14:40'))
                for actions,branch in zip(original,account.model_plan['scenarios']):
                    self.assertEqual(branch['actions'],actions)
                    for field in ('recognition','invalidations'):
                        self.assertEqual(branch[field][0]['at'],'14:40');self.assertEqual(branch[field][0]['conditions'][0]['value'],10.)
                if account.cm is not None:account.cm.__exit__(None,None,None);account.cm=None
        finally:training_account.BOOK=old

    def test_omitted_new_buy_types_are_supplied_by_model_without_rewriting_orders(self):
        old=training_account.BOOK;repairs=[];original=[]
        def incomplete(root,identity,system,payload,**kw):
            if 'missing_buy_types' in payload:
                repairs.append(payload)
                return dict(entry_types=[dict(target=r['target'],entry_type='分歧低吸') for r in payload['missing_buy_types']]),dict(model='mimo-v2.6-pro',usage={},input_bytes=100)
            answer,record=call(root,identity,system,payload,**kw)
            for branch in answer['scenarios']:
                for action in branch['actions']:action.pop(3)
            original.append(deepcopy(answer));return answer,record
        try:
            with TemporaryDirectory() as tmp:
                root=Path(tmp);b=bundle();account=ModelAccount(b,root,datetime.now(TZ),end='2024-01-03',call=incomplete,input_factory=Input)
                result=account.run_exam(Tape(b),until='2024-01-02')
                self.assertEqual(len(repairs),1);self.assertEqual(len(original),1)
                self.assertEqual(result['sessions'],1);self.assertEqual(len(account.trades),3)
                saved=json.loads((root/'plans/2024-01-02.json').read_text('utf8'))
                for source,branch in zip(original[0]['scenarios'],saved['answer']['scenarios']):
                    for old_action,new in zip(source['actions'],branch['actions']):
                        self.assertEqual(new['entry_type'],'分歧低吸')
                        self.assertEqual((new['symbol'],new['target_weight'],new['execution']['limit_price'],new['execution']['when'],new['reason'],new['exit_plan']),
                            (account.b['symbols'][int(old_action[0][-4:])-1],old_action[3],10.,old_action[8],old_action[9],old_action[10]))
        finally:training_account.BOOK=old

    def test_missing_review_is_repaired_without_regenerating_trade_plan(self):
        old=training_account.BOOK;repairs=[];night_calls=[]
        def incomplete(root,identity,system,payload,**kw):
            if 'account_reconciliation' in payload:
                self.assertNotIn('2024-',json.dumps(payload));repairs.append(identity)
                return dict(actual_scenario=None,recognition_verdict='只按输入事实',basis='剧情判定未知',execution_verdict='见实际成交'),dict(model='mimo-v2.6-pro',usage={},input_bytes=100)
            night_calls.append(identity);answer,record=call(root,identity,system,payload,**kw)
            answer.pop('yesterday_review');return answer,record
        try:
            with TemporaryDirectory() as tmp:
                root=Path(tmp);b=bundle()
                account=ModelAccount(b,root,datetime.now(TZ),end='2024-01-03',call=incomplete,input_factory=Input)
                result=account.run_exam(Tape(b))
                self.assertEqual(len(night_calls),2);self.assertEqual(len(repairs),1)
                self.assertEqual((result['buy_fills'],result['sell_fills']),(6,3))
                plan=json.loads((root/'plans/2024-01-03.json').read_text('utf8'))
                self.assertIsNone(plan['answer']['yesterday_review']['actual_scenario'])
        finally:training_account.BOOK=old

    def test_interrupted_close_export_does_not_duplicate_ledger_trades(self):
        old=training_account.BOOK
        try:
            with TemporaryDirectory() as tmp:
                root=Path(tmp);b=bundle();cutoff=datetime.now(TZ)
                account=ModelAccount(b,root,cutoff,end='2024-01-03',call=call,input_factory=Input)
                original=account.ledger._save
                def interrupt(db,s,at,kind):
                    if kind=='CLOSE':raise RuntimeError('fixture interruption before close commit')
                    return original(db,s,at,kind)
                try:
                    with patch.object(account.ledger,'_save',side_effect=interrupt):
                        with self.assertRaisesRegex(RuntimeError,'fixture interruption'):account.run_exam(Tape(b),until='2024-01-02')
                finally:
                    if account.cm is not None:
                        account.cm.__exit__(RuntimeError,RuntimeError('rollback fixture'),None);account.cm=None
                self.assertTrue((root/'days/2024-01-02.json').exists())
                resumed=ModelAccount(b,root,cutoff,end='2024-01-03',call=call,input_factory=Input,resume=True)
                final=resumed.run_exam(Tape(b))
                self.assertEqual(final['buy_fills'],6);self.assertEqual(final['sell_fills'],3)
                self.assertEqual(len(resumed.ledger.trades('trader-xuntian-v1')),9)
        finally:training_account.BOOK=old

    def test_real_runtime_crosses_later_bars_and_preserves_same_account_on_resume(self):
        old=training_account.BOOK
        try:
            with TemporaryDirectory() as tmp:
                root=Path(tmp);b=bundle();cutoff=datetime.now(TZ)
                account=ModelAccount(b,root,cutoff,end='2024-01-03',call=call,input_factory=Input)
                result=account.run_exam(Tape(b),until='2024-01-02')
                self.assertEqual(result['sessions'],1);self.assertEqual(len(account.trades),3)
                self.assertTrue(all(r['recorded_at'][11:16]=='09:32' for r in account.trades))
                resumed=ModelAccount(b,root,cutoff,end='2024-01-03',call=call,input_factory=Input,resume=True)
                final=resumed.run_exam(Tape(b))
                self.assertEqual(final['sessions'],2);self.assertEqual(final['buy_fills'],6);self.assertEqual(final['sell_fills'],3)
                self.assertEqual(final['T1_violations'],0);self.assertEqual(final['price_or_clock_violations'],0)
                self.assertEqual(resumed.equity[0],account.equity[0])
        finally:training_account.BOOK=old


if __name__=='__main__':unittest.main()
