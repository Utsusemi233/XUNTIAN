"""Read-only environment reference under the rewritten #29 (22:15).

Uses already obtained data. Produces no allocation, order, forced sell, stop,
pause, or defensive-asset selection. The old A draft is archived, not adopted.
"""
from datetime import datetime,timedelta,timezone
from pathlib import Path
import argparse
import json
import math

import pandas as pd

HERE=Path(__file__).resolve().parent
DATA=HERE/'data'
TZ=timezone(timedelta(hours=8))
INSTRUCTION='#29 rewritten version 2026-11-06 22:15'


def finite(row,key):
    x=row.get(key)
    return float(x) if x is not None and not pd.isna(x) and math.isfinite(float(x)) else None


def reference_signals(row):
    price=finite(row,'hs300_raw_close');ma120=finite(row,'hs300_ma120')
    diffusion=finite(row,'diffusion220');retreat=finite(row,'retreat_streak')
    vix=finite(row,'vix_close');us10=finite(row,'us10y_change5_bp')
    li=row.get('li_alert_high');li=bool(li) if li is not None and not pd.isna(li) else None
    external_parts=dict(li_alert_high=li,vix_above25=None if vix is None else bool(vix>25),
        us10y_5d_rise20bp=None if us10 is None else bool(us10>=20))
    parts=list(external_parts.values())
    external=True if any(v is True for v in parts) else False if all(v is False for v in parts) else None
    values=dict(trend=None if price is None or ma120 is None else bool(price<ma120),
        diffusion=None if diffusion is None else bool(diffusion<.5),
        emotion=None if retreat is None else bool(retreat>=3),external=external)
    known=sum(v is True for v in values.values());missing=[k for k,v in values.items() if v is None]
    return dict(values=values,external_components=external_parts,conditions_met=known if not missing else None,
        conditions_met_range=[known,known+len(missing)],missing_reference_signals=missing,
        role='environment_reference_only',execution_effect='none')


def build_reference(row,source):
    day=row['day']
    if source['signal_day']!=day:raise ValueError('Source metadata belongs to a different signal day')
    needed=('hs300_raw_close','hs300_ma120','diffusion220','diffusion_stocks','weighted_free_cap_cny',
        'known_free_cap_coverage','diffusion_lag_day','emotion','retreat_streak','vix_close','vix_value_date',
        'vix_available_at','us10y_pct','us10y_change5_bp','value_date','available_at','turnover_yuan',
        'turnover_median60_prior','turnover_ratio60','volume_regime','source_observed_at',
        'emotion_observed_at','hs300_observed_at','li_alert_high')
    components={}
    for k in needed:
        value=row.get(k)
        components[k]=None if value is None or pd.isna(value) else value.isoformat() if isinstance(value,pd.Timestamp) else value.item() if hasattr(value,'item') else value
    provenance=source['provenance']
    return dict(kind='environment_reference',active_instruction=INSTRUCTION,signal_day=day,
        data_cutoff=source['data_cutoff'],rendered_at=datetime.now(TZ).isoformat(),
        signals=reference_signals(row),components=components,
        sources=dict(
            trend=dict(file='workspace/tournament/midline19/bars.parquet',observed_at=components['hs300_observed_at']),
            diffusion=dict(price_source=provenance['market_source'],closing_packets=provenance['closing_packet_source'],
                free_share_file='workspace/tournament/midline19/cap_panels.npz',
                latest_raw_share_day=provenance['free_share_source_last'],share_axis_last=provenance['free_share_axis_last'],
                maximum_carry_sessions=provenance['free_share_ffill_max_sessions']),
            emotion=dict(file='workspace/trader/env/labels.parquet',observed_at=components['emotion_observed_at']),
            volume=dict(file='workspace/tournament/env_features.parquet',observed_at=components['source_observed_at'],basis='preceding 60 closed sessions median'),
            vix=dict(file=str(DATA/'vix-history.csv'),source='https://cdn.cboe.com/api/global/us_indices/daily_prices/VIX_History.csv',
                clock='value date plus next calendar day 07:00 China; reconstructed availability, not vintage receipt'),
            us10y=dict(file='workspace/tournament/midline19/macro_features.parquet',clock='existing conservative H15 release alignment; 5 A-share evaluation sessions')),
        missing_inputs=['Accepted contemporaneous historical Li-alert series is absent; no frozen teacher mapping was rebuilt'],
        module_scope='Reference input for the next plan; does not revise the published 2026-11-06 plan',
        superseded_draft=dict(status='not_for_adoption',archive=str(HERE/'superseded/A-draft-before-29-rewrite.json'),
            raw_defensive_asset_data='retained as historical evidence only; not an eligible trading universe'),
        model_calls=0,account_writes=False,production_files_changed=False)


def write_report(result):
    c=result['components'];s=result['signals'];v=s['values'];fmt=lambda x:'缺失' if x is None else f'{x:.5f}'
    diffusion='缺失' if c['diffusion220'] is None else f"{c['diffusion220']:.2%}"
    count=str(s['conditions_met']) if s['conditions_met'] is not None else f"{s['conditions_met_range'][0]}–{s['conditions_met_range'][1]}"
    lines=[f"# #29 环境参考：{result['signal_day']}",'',
        f"四项参考中{count}项条件成立；量能为{c['volume_regime']}（相对前60交易日中位数{c['turnover_ratio60']:.3f}倍）。这些数值只供交易员判断机会与出手大小，不导出股票档位或默认配置。",'',
        '| 参考 | 条件成立 | 已取得数据 |','| --- | --- | --- |',
        f"| 趋势 | {v['trend']} | 沪深300 {fmt(c['hs300_raw_close'])} < MA120 {fmt(c['hs300_ma120'])} |",
        f"| 扩散 | {v['diffusion']} | 220日自由流通市值加权比例 {diffusion}；{int(c['diffusion_stocks']) if c['diffusion_stocks'] is not None else '缺失'}只可计算股票，权重原始股本最新{result['sources']['diffusion']['latest_raw_share_day']}，最多沿用5个交易日 |",
        f"| 情绪 | {v['emotion']} | {c['emotion']}连续{int(c['retreat_streak']) if c['retreat_streak'] is not None else '缺失'}天 |",
        f"| 外部 | {v['external']} | VIX {fmt(c['vix_close'])}（{c['vix_value_date']}）；美10年5评估日变化{fmt(c['us10y_change5_bp'])}bp；李大霄字段缺失 |",'',
        ('外部是OR关系：当晚VIX已高于25，因此李大霄缺项不影响外部条件成立；没有把缺项填成0，也没有重建旧老师映射。' if s['external_components']['vix_above25'] is True else '外部按明确子项取OR，未取得且不能判断的子项保留未知；没有重建旧老师映射。')+'历史可得时钟的假设与本次实际取得时间分别保留。', '',
        '逐项来源：趋势为midline19/bars.parquet；扩散为原生daily_ohlc.npz、11/6实际收盘包和cap_panels.npz；情绪为trader/env/labels.parquet；量能为tournament/env_features.parquet；VIX为官方Cboe日线；美10年为既有macro_features.parquet及H15时钟。source和available_at见latest.json。', '',
        '旧A“20%股票＋80%511260”、宽基红利各半、强制档位、五日升档，以及回撤强制动作的待采用输出已撤下，原稿在superseded/标为已取代。国债和货币ETF已取得的原始数据保留作历史证据，不再参与当前模块输出或选股。', '',
        '按#29的22:15重写版，仓位由机会决定，四信号仅供环境参考；本模块没有12%单笔保险或30%回撤停仓。正式交易员、规则、对照与严格T+1迁移由根负责。', '',
        '未重取已得数据，未调用模型，未重跑旧考试，未修改run/inputs/evening/ledger、现有纸面账户或已发布的11/6预案。参考结果供下一份预案使用，不代表新版规则验收。']
    (HERE/'结果.md').write_text('\n'.join(lines)+'\n',encoding='utf8')


def prepare(day,features=DATA/'prepared-features.parquet',metadata=DATA/'environment-source-metadata.json'):
    frame=pd.read_parquet(features);selected=frame.loc[frame.day.eq(day)]
    if len(selected)!=1:raise ValueError('Exactly one obtained signal-day row is required; do not carry a different day forward')
    source=json.loads(Path(metadata).read_text('utf8'))
    result=build_reference(selected.iloc[0].to_dict(),source)
    body=json.dumps(result,ensure_ascii=False,indent=2,allow_nan=False)
    (HERE/'latest.json').write_text(body,encoding='utf8')
    (HERE/'current').mkdir(exist_ok=True)
    (HERE/'current'/f'{day}.json').write_text(body,encoding='utf8')
    write_report(result)
    print(json.dumps(dict(kind=result['kind'],signal_day=day,conditions_met=result['signals']['conditions_met'],volume=result['components']['volume_regime']),ensure_ascii=False))
    return result


def main():
    parser=argparse.ArgumentParser(description='Environment reference only; superseded A allocation commands are unavailable')
    parser.add_argument('command',choices=['prepare']);parser.add_argument('--day',required=True)
    parser.add_argument('--features',type=Path,default=DATA/'prepared-features.parquet')
    parser.add_argument('--metadata',type=Path,default=DATA/'environment-source-metadata.json')
    args=parser.parse_args();prepare(args.day,args.features,args.metadata)


if __name__=='__main__':main()
