"""One descriptive table for J's feedback ladder, without a new environment grid."""
from datetime import datetime
from pathlib import Path
import json
import sys

import numpy as np
import pandas as pd

HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE))
from feedback import OUT,TZ,aware,file_time,atomic_json

# Fixed before reading outcomes. Zero is the literal profit/no-profit baseline.
SPEC=dict(horizons_sessions=[1,2,3],horizon_clock='signal sessions after condition close; outcomes mature one further session later',
    low_absorption_profit='strong_ma5_next_return > 0',
    low_absorption_not_profit='strong_ma5_next_return <= 0',
    reaction_profit='matured floor_rebound_t1_price_return > 0; fixed-buy-reference next-close price proxy, not same-day floor success or realized net profit',
    use='retrospective conditional means only, never a new trading gate or environment cell')


def build(as_of=None,out=OUT):
    root=Path(out);cutoff=aware(as_of) if as_of else datetime.now(TZ)
    path=root/'by_day.parquet'
    if file_time(path)>cutoff:raise ValueError('Historical feedback not available at cutoff')
    f=pd.read_parquet(path).sort_values('day').reset_index(drop=True)
    f=f.loc[f.day.le(cutoff.date().isoformat())].reset_index(drop=True)
    ma=f.strong_ma5_next_return
    reaction=f.get('floor_rebound_t1_price_return',pd.Series(np.nan,index=f.index))
    events={'反核挣钱':reaction.notna()&reaction.gt(0),'低吸挣钱':ma.notna()&ma.gt(0),'低吸不挣钱':ma.notna()&ma.le(0)}
    metrics={'floor_rebound_t1_price_return':'反核次日收盘价格反馈','strong_ma5_next_return':'MA5低吸价格反馈','tail_next_high_amplitude':'尾盘次日冲高机会幅度',
             'first_board_next_premium':'首板次日溢价','yesterday_limit_premium':'昨涨停股溢价'}
    rows=[]
    for name,mask in events.items():
        for horizon in SPEC['horizons_sessions']:
            row=dict(event=name,horizon_sessions=horizon,event_rows=int(mask.sum()),
                outcome_offset_sessions=horizon+1,
                status='descriptive_matured_price_proxy' if name!='反核挣钱' or reaction.notna().any() else 'missing_matured_reaction_price_feedback')
            for metric in metrics:
                future=f.get(metric,pd.Series(np.nan,index=f.index)).shift(-(horizon+1))
                future_cohort=f.get(metric+'__cohort_day',pd.Series(None,index=f.index,dtype=object)).shift(-(horizon+1))
                # Day d+1 feedback belongs to a day-d entry, preceding the
                # condition's close. Start with post-condition signal days.
                observed=future.loc[mask&future.notna()&future_cohort.gt(f.day)]
                row[metric]=float(observed.mean()) if len(observed) else None
                row[metric+'__n']=len(observed)
            rows.append(row)
    table=pd.DataFrame(rows);table.to_csv(root/'反馈阶梯.csv',index=False,encoding='utf-8-sig')
    line='按已成熟的反核及低吸价格代理比较后续信号的条件均值；反核采用固定买价至次日收盘标记，早盘卖法穿价另列于原生历史表。样本覆盖见 floor-history/summary.json，缺源不记成零，不能据此声称完整净策略或因果阶梯已经验证。\n\n'
    line+='| 当日收盘已知反馈 | 之后第几交易日入场信号 | 事件日数 | 反核收盘价格反馈（n） | 低吸均反馈（n） | 尾盘冲高机会（n） | 首板溢价（n） |\n| --- | ---: | ---: | ---: | ---: | ---: | ---: |\n'
    for r in rows:
        values=[]
        for metric in list(metrics)[:4]:
            v=r[metric];values.append('缺项' if v is None else f'{v:.2%}（{r[metric+"__n"]}）')
        line+=f'| {r["event"]} | {r["horizon_sessions"]} | {r["event_rows"]} | '+ ' | '.join(values)+' |\n'
    line+='\n按状态出现后第1–3交易日的信号对比，其次日结果到第2–4日才成熟，排除状态尚未知时已入场的样本。0 为赚钱/不赚钱的字面分界，未搜索阈值。冲高列是潜在幅度，不是兑现收益；重叠事件与市场共同变化未作因果解释。未成熟结果不进入当晚九列输入。\n'
    (root/'反馈阶梯.md').write_text(line,encoding='utf8')
    result=dict(available_at=datetime.now(TZ).isoformat(),source=str(path),first_day=f.day.iloc[0],last_day=f.day.iloc[-1],
        specification=SPEC,event_counts={k:int(v.sum()) for k,v in events.items()},
        reaction_price_feedback_observed_days=int(reaction.notna().sum()),
        unconditional_feedback={key:dict(value=float(f[key].mean()) if key in f and f[key].notna().any() else None,
            sample_days=int(f[key].notna().sum()) if key in f else 0) for key in metrics},
        three_state_price_proxy_table_computed=bool(reaction.notna().any()),
        complete_three_stage_test=False,missing='full-market source completeness and realized/net reaction profit convention; this is an observed-cohort price-proxy comparison',
        account_writes=False,return_exam_runs=0,model_calls=0)
    atomic_json(root/'feedback-ladder.json',result)
    print(json.dumps(result,ensure_ascii=False),flush=True)
    return result


if __name__=='__main__':build()
