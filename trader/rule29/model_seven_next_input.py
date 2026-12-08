"""Next-exam input adapter; it never changes the active supp7 account."""
from pathlib import Path
import sys
HERE=Path(__file__).resolve().parent;WORK=HERE.parents[1]
sys.path[:0]=[str(HERE),str(WORK)]
from model_seven_exam import SevenInput,PRO
from trader.additional_context import build as build_context,compact as compact_context
from trader.t_orders import sellable

T_PROMPT='做T只用已有可卖仓。由你指定buy_sell先买后卖或sell_buy先卖后买、股数及两腿各单一限价/时段/撤单，数量不得超过输入可卖量；新买仓不提供当日卖量。两腿同日完成才算做T，未完成按实际敞口和费用记账。'

class NextInput(SevenInput):
    prompt=PRO+T_PROMPT
    input_budget=14700
    def prepare_candidate_payload(self,payload,symbols):
        feedback=payload.get('昨日对账',{}).get('known_stock_close_feedback')
        if isinstance(feedback,dict):
            payload['昨日对账']['known_stock_close_feedback']={k:v for k,v in feedback.items() if k in symbols}
            payload['昨日对账']['stock_feedback_scope']='仅本次候选/持仓；账户及打法汇总不变'
        payload['新闻标题']=payload['新闻标题'][:1 if len(symbols)<=3 else 2]
        return payload
    def additional_context(self,day,decision_at,symbols,state,nextday):
        self.next_context=build_context(self.b,self.b['days'].index(day),symbols,decision_at)
        self.t_inventory=[[symbol,sleeve,sellable(state,symbol,sleeve,nextday)] for symbol,sleeve in sorted({(l['symbol'],l['sleeve']) for l in state['lots']})]
        return self.next_context
    def additional_fields(self,context,symbols):
        result=compact_context(context,symbols)
        result['做T可卖旧仓']=dict(列=['代码','账本','股数'],行=self.t_inventory,规则='只用已有可卖仓，两腿同日实际成交才完成，守T+1')
        return result

if __name__=='__main__':
    import argparse,json,sqlite3
    from datetime import datetime
    from model_exam_minutes import named_bundle
    from model_six_exam import OLD
    from training_account import TZ
    from observation import atomic_json
    from model_exam_support import compact
    p=argparse.ArgumentParser();p.add_argument('--day',default='2026-01-05');a=p.parse_args()
    b=named_bundle();t=b['days'].index(a.day)
    with sqlite3.connect((OLD/'training.sqlite').resolve().as_uri()+'?mode=ro',uri=True) as db:
        states=[json.loads(row[0]) for row in db.execute("SELECT state FROM history WHERE kind IN ('INIT','CLOSE') ORDER BY seq")]
    state=next(s for s in reversed(states) if (s['close_days'][-1] if s['close_days'] else '0000')<a.day)
    review=json.loads((OLD/'inputs'/(a.day+'.json')).read_text('utf8'))['payload'].get('昨日对账',{})
    reader=NextInput(b,datetime.now(TZ),HERE/'daily_exam_v2/model-v31-real-supp7')
    payload,key=reader.build(t-1,state,a.day,review)
    payload['执行字段就绪']=dict(股票分钟=True,指数=['SH000300','SZ399006'],市场计数=False,
        说明='指数为ETF代理；缺全市计数时用同题材名单计数。',竞价='原生竞价或开盘代理，实际可见时刻才匹配')
    size=len((reader.prompt+compact(payload)).encode('utf8'));assert size<=15000
    path=HERE/'daily_exam_v2/model-v31-real-supp7-next-inputs'/(a.day+'-combined.json')
    atomic_json(path,dict(payload=payload,key=key,input_bytes=size,scope='下一轮输入QA，旧样本状态仅用于检查预算；没有模型调用'))
    print(compact(dict(path=str(path),bytes=size,candidates=len(key['assets']),sellable=reader.t_inventory)))
