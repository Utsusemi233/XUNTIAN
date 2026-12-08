"""One fixed teacher-alert overlay on the existing historical A_risk account."""
import json
from pathlib import Path
import sys

import pandas as pd

WORK=Path(__file__).resolve().parent.parent
sys.path.insert(0,str(WORK/'tournament'))
from p2_replay import OUT as OLD,state_signals,etf_book,statistics
from p2_cash17 import CashIncome,CASH_PATH
from tournament import _calendar

OUT=WORK/'private/research/teacher-interpret20'
RULE=dict(rule_id='li-alert-literal-positive-half-next-open-v1',
          definition='按指令20使用当日李大霄警惕题最大字面分>=1，只将紧随其后的下一交易日A_risk上限乘0.5；无新可解释材料时沿原A_risk，不续期不猜中性。',
          threshold=1,multiplier=.5,search=False,fees='原实际买卖额各0.1%',cash='原#17 NAV现金计息',
          purpose='检查这层警惕是否改善现有风险仓位；只作历史参考，不自动修改3.0守则')


def prepare():
    path=OUT/'alert-literal-comparison-rule.json'
    if not path.exists():path.write_text(json.dumps(RULE,ensure_ascii=False,indent=2),encoding='utf8')
    return dict(status='fixed_rule_ready',path=str(path))


def run():
    rule=json.loads((OUT/'alert-literal-comparison-rule.json').read_text('utf8'))
    if rule!=RULE:raise ValueError('Keep the predefined rule; do not choose another after results')
    alerts=json.loads((OUT/'li-alert-history.json').read_text('utf8'))
    caps={r['day']:.5 for r in alerts if r['li_alert']>=1}
    if not caps:return dict(status='no_positive_alerts')
    probabilities=pd.read_csv(OLD/'probabilities.csv.gz')
    extra=pd.read_csv(OLD/'extension-probabilities.csv.gz')
    signals,_=state_signals(probabilities)
    for r in extra.loc[extra.template.eq('hs300_entry_adverse_gt3_5d')].itertuples():
        signals.setdefault(r.day,{})['risk']=1-getattr(r,'aggregate')
    rates=pd.read_csv(CASH_PATH)
    prices=pd.read_csv(OLD/'inputs/ETF510300-unadjusted.csv').set_index('date')
    dividends=pd.read_csv(OLD/'inputs/ETF510300-dividends.csv')
    book,trades=etf_book(prices,signals,dividends,'risk',_calendar(),cash_model=CashIncome(rates),cap_multipliers=caps)
    book['book']='A_risk_li_alert';trades['book']='A_risk_li_alert'
    prior=pd.read_csv(OLD/'diagnostics17/cash-equity.csv.gz')
    prior=prior.loc[prior.book.isin(['A_risk','A_cash','A_full'])]
    first=min(caps)
    expected=prior.loc[prior.book.eq('A_risk') & prior.day.le(first)].set_index('day').nav
    actual=book.loc[book.day.le(first)].set_index('day').nav
    if ((actual-expected).abs()>1e-12).any():raise ValueError('Account changed before any new alert could act')
    combined=pd.concat([prior,book],ignore_index=True)
    summary=statistics(combined)
    book.to_csv(OUT/'li-alert-equity.csv.gz',index=False)
    trades.to_csv(OUT/'li-alert-trades.csv.gz',index=False)
    summary.to_csv(OUT/'li-alert-paper-summary.csv',index=False)
    segment=[]
    calendar=_calendar();start=next(d for d in calendar if d>first)
    for name,g in combined.loc[combined.day.ge(start)].groupby('book'):
        original=combined.loc[combined.book.eq(name)].sort_values('day')
        before=original.loc[original.day.lt(start)].iloc[-1].nav
        path=pd.Series([1.]+(g.sort_values('day').nav/before).tolist())
        segment.append(dict(book=name,start=start,end=g.day.max(),sessions=len(g),
                            return_net=float(path.iloc[-1]-1),max_drawdown=float((1-path/path.cummax()).max())))
    (OUT/'li-alert-overlap-period.json').write_text(json.dumps(segment,ensure_ascii=False,indent=2),encoding='utf8')
    return dict(status='complete',positive_alert_days=len(caps),first_effect_day=start,
                fixed_full=summary.loc[summary.period.eq('full'),['book','annualized','max_drawdown']].to_dict('records'),
                overlap=segment)


if __name__=='__main__':
    print(json.dumps(prepare() if '--prepare' in sys.argv else run(),ensure_ascii=False))
