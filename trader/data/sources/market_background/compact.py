"""Small market background view with detail retained in the source packet."""
from datetime import datetime,timedelta,timezone
from pathlib import Path
import json
from .enrich import RUN

TZ=timezone(timedelta(hours=8))


def build(run=RUN, version='v2'):
    if version not in ('v2','v3'):raise ValueError('unsupported version')
    run=Path(run);src=run/('latest-'+version+'.json');d=json.loads(src.read_text(encoding='utf8'))
    out={'schema':'market-background-compact-v1','market_day':d['market_day'],
         'overseas':[{'index':x['instrument'].split('(')[0], 'day':x['market_date'], 'close':x['close_points'],
                      'change_pct':x['change_pct'],'observed_at':x['observed_at']} for x in d['overseas']],
         'bank_tech':[{'index':x['name'],'code':x['symbol'],'day':x['market_date'],
                       'close':x['close_points'],'change_pct':x['change_pct'],'observed_at':x['observed_at']} for x in d['bank_vs_technology']],
         'turnover':{'day':d['turnover']['market_date'],'amount_yuan':d['turnover']['active_sh_sz_equities_amount_yuan'],
                     'scope':'沪深活跃股票样本求和','observed_at':d['turnover']['observed_at']},
         'etf_share_estimates':[{'symbol':x['symbol'],'day':x['latest_share_estimate'].get('market_date'),
                                 'estimated_cny':x['latest_share_estimate'].get('value_cny'),
                                 'status':x['latest_share_estimate']['status'],
                                 'observed_at':x['latest_share_estimate'].get('observed_at')} for x in d['etf_flows']],
         'etf_estimate_definition':'份额较前一交易日增减×同日收盘价；仅资金代理，不识别买方。11/6份额尚未取得。',
         'margin':{'day':'2026-11-05','sse_yuan':d['margin']['previous_sse_only']['combined_balance_yuan'],
                   'sse_observed_at':d['margin']['previous_sse_only']['observed_at'],'szse':'缺失：连接失败',
                   'nov6':'尚无两市完整数据'},
         'kpl_strength':'后置，不用于实时盘中认法',
         'published_at':'各项真实首次发布时间未取得', 'details_path':str(src)}
    now=datetime.now(TZ); out['available_at']=(now+timedelta(seconds=10)).isoformat()
    path=run/('compact-'+version+'.json');path.write_text(json.dumps(out,ensure_ascii=False,separators=(',',':'))+'\n',encoding='utf8')
    if datetime.now(TZ)>=datetime.fromisoformat(out['available_at']):raise RuntimeError('availability bound exceeded')
    return {'path':str(path),'bytes':path.stat().st_size,'available_at':out['available_at']}


if __name__=='__main__':
    import argparse
    p=argparse.ArgumentParser();p.add_argument('--version',choices=('v2','v3'),default='v2');a=p.parse_args()
    print(json.dumps(build(version=a.version),ensure_ascii=False))
