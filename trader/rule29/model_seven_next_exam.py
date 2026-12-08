"""Next-round controller adapter; importable, with no automatic exam launch."""
from copy import deepcopy
from datetime import datetime
from pathlib import Path
import sys,json
HERE=Path(__file__).resolve().parent;WORK=HERE.parents[1]
sys.path[:0]=[str(HERE),str(WORK)]
from model_seven_exam import SevenAccount,COMPILER
from model_seven_next_input import NextInput
from trader import t_orders
from trader import screenplay
from observation import atomic_json

T_COMPILER='做T动作:{symbol,sleeve,action:"做T",sequence:"sell_buy"或"buy_sell",quantity:原文股数,reason,execution:{buy:{type:"limit",start,end,limit_price,basis:含买价和时段的原句},sell:同样字段且basis含卖价时段原句}}。顺序/两腿价格/股数缺任一则整笔仅人工参考，不代选。action_sources仍引完整做T原段，含已有可卖仓依据。'

class NextAccount(SevenAccount):
    input_type=NextInput;pro_system=NextInput.prompt;compile_system=COMPILER+'\n'+T_COMPILER
    version='supp7-next'
    def observe(self,t,at,native_rows):
        super().observe(t,at,native_rows)
        if not self.s.get('t_plans'):return
        day=self.b['days'][t];events=[]
        for symbol,r in native_rows:
            if not bool(r.get('input_valid',False)):continue
            start=r['bar_start'].isoformat();event=dict(symbol=symbol,day=day,kind='minute',start_at=start,end_at=at,
                observed_at=self.cutoff.isoformat(),source=str(r.get('source_file','verified_native_research_cache')),
                price_basis='unadjusted',can_match=bool(r.get('can_match',False)),
                interval_minutes=int(r.get('interval_minutes',(datetime.fromisoformat(at)-r['bar_start']).total_seconds()/60)),
                **{k:float(r[k]) for k in ('open','high','low','close','volume_shares')})
            observed=self.observed.get(symbol,{})
            for key in ('previous_close','upper_limit','lower_limit','ma5','ma10'):event[key]=observed.get(key)
            event.update(upper=observed.get('upper_limit'),lower=observed.get('lower_limit'))
            # Ordinary orders have already matched this completed native bar.
            used=sum(trade['quantity'] for trade in self.trades if trade['day']==day and trade['symbol']==symbol and trade.get('bar_start')==start and not trade.get('t_plan'))
            self.s['marks'][symbol].update(market_at=at,execution_used_quantity=used)
            events.append(event)
        trades,checks=t_orders.process(self.ledger,self.db,self.s,events,datetime.fromisoformat(at),replay=True)
        self.trades.extend(trades)
        for trade in trades:
            parent=self.s['t_plans'][trade['t_plan']]
            if trade['side']=='buy':
                previous=self.s['training_positions'].get(parent['origin']['id'],{})
                meta=deepcopy(previous);meta.update(buy_index=t,gross_entry_raw=trade['price'],plan_id=trade['order_id'],exit_intent_reason='model_T_existing_holding_exit')
                if 'kind' not in meta:
                    import training_account as training
                    from trader.conditions import ENTRY_TYPES
                    meta['kind']=training.BUY_TYPES.index(ENTRY_TYPES[parent['origin']['entry_type']])
                self.s['training_positions'][trade['order_id']]=meta
            self.transitions.append(dict(order_id=trade['order_id'],at=at,status='filled',reason='T_actual_native_leg'))
    def close_day(self,t):
        t_orders.expire(self.s,datetime.fromisoformat(self.b['days'][t]+'T15:00:00+08:00'))
        return super().close_day(t)
    def _record_close(self,t):
        review=super()._record_close(t);day=self.b['days'][t]
        plan=json.loads((self.out/'plans'/(day+'.json')).read_text('utf8'))['answer']
        planned=sum(a.get('action')=='做T' for branch in screenplay.branches(plan) for a in branch['actions'])
        manual=sum(isinstance(note,dict) and note.get('transcribed_action',{}).get('action')=='做T' for branch in screenplay.branches(plan) for note in branch.get('manual_reference',[]))
        parents=[p for p in self.s.get('t_plans',{}).values() if p['day']==day]
        if planned or manual or parents:
            summary=dict(planned=planned+manual,activated=len(parents),completed=sum(p['status']=='completed' for p in parents),
                partial=sum(p['status'].startswith('partial') for p in parents),manual=manual,leg_trades=sum(len(p['fills']) for p in parents))
            review['t_execution']=summary;path=self.out/'days'/(day+'.json');closed=json.loads(path.read_text('utf8'))
            closed['t_execution_summary']=summary;closed['review']=review;atomic_json(path,closed)
        return review
