"""Shared A/B appendix-seven second batch, selected by the next exam only."""
from pathlib import Path
import json
import pandas as pd
from .additional_inputs import attributes,seats,analogues,analogue_input,known_j_cases,futures_basis
from .data.sources.research_context import ResearchSources

WORK=Path(__file__).resolve().parents[1]

def build(bundle,t,symbols,decision_at):
    day=bundle['days'][t];source=ResearchSources()
    try:
        basic=source.table('daily_basic',day=day)
        if basic is None:basic=pd.DataFrame()
        attrs={}
        for symbol in symbols:
            financial=source.financial(symbol[2:]+'.'+symbol[:2],decision_at)
            attrs[symbol]=attributes(bundle,t,symbol,basic,financial if financial is not None else pd.DataFrame(),decision_at)
        dates=bundle['days'][max(0,t-4):t+1];frames=[];covered=[]
        for date in dates:
            frame=source.table('top_inst',day=date)
            if frame is not None:
                covered.append(date)
                if not frame.empty:frames.append(frame)
        dragons=pd.concat(frames,ignore_index=True) if frames else pd.DataFrame(columns=['ts_code','trade_date','exalter','side'])
        tags=json.loads((WORK/'trader/data/seat_classifications.json').read_text('utf8'))['entries']
        seat={symbol:seats(dragons,symbol,day,bundle['days'],classifications=tags,covered_days=covered,as_of=decision_at) for symbol in symbols}
        index=pd.read_parquet(WORK/'tournament/midline19/bars.parquet');index=index[index.symbol.eq('SH000300')]
        feedback=pd.read_parquet(WORK/'trader/rule29/style_feedback/by_day.parquet');similar=analogues(index,feedback,day)
        future=source.table('fut_daily',day=day)
        needed=set(future.loc[future.ts_code.str.match(r'IF\d{4}\.CFX')&pd.to_numeric(future.vol,errors='coerce').gt(0),'ts_code']) if future is not None and not future.empty else set()
        contracts=source.contracts(day,needed)
        basis=futures_basis(future,index,day,contracts) if future is not None and contracts is not None else dict(status='缺同日期货基准源')
        library=WORK/'trader/带教/历史对标库.jsonl';cases=known_j_cases(library,decision_at,signal_day=day) if library.exists() else []
        return dict(day=day,decision_at=decision_at,attributes=attrs,seats=seat,analogues=similar,
            analogue_input=analogue_input(similar,decision_at,cases),futures=basis,northbound=source.northbound(day))
    finally:source.close()

def compact(context,symbols):
    """Keep every requested field; reduce candidates upstream when over budget."""
    rows=[];seat_rows=[];sources=[]
    for symbol in sorted(symbols):
        a=context['attributes'][symbol];f={k:v for k,v in a['financial'].items() if k!='clock'}
        rows.append([symbol,a['board'],a['常规板幅'],a['监管'],a['circulating_value_yi'],a['year_limit_up_closes'],
            a['covered_traded_days'],a['pe_ttm'],f])
        s=context['seats'][symbol]
        displayed=[]
        for r in s['rows']:
            category='I' if r['category']=='机构席位显示名' else '?' if r['category']=='游资/量化身份缺' else r['category']
            if r['category'] in ('量化（报道标签）','游资（报道标签）'):category='Q' if r['category'].startswith('量化') else 'Y'
            row=[r['seat'],category,r['previous5_sessions'],r['side']]
            if r['source']:
                if r['source'] not in sources:sources.append(r['source'])
                row.append(sources.index(r['source']))
            displayed.append(row)
        seat_rows.append([symbol,bool(s['rows']),s['previous5_coverage_complete'],displayed])
    return dict(个股属性=dict(列=['代码','板','常规幅','监管','流通亿','年涨停收盘数','年有效交易日','PE_TTM','已公告业绩'],行=rows,
            公告钟='只有日期的公告次日零点起用，历史修订首发版本未证；null=缺'),
        龙虎榜=dict(列=['代码','前日记录','前五日覆盖完整','席位:显示名/分类/同名五日次数/买卖榜/来源索引'],行=seat_rows,来源=sources,
            口径='前日盘后；I=机构显示名，非同一资金；Y/Q=游资/量化报道标签，非当日身份核实；?=缺；可选末列来源'),
        历史对标=context['analogue_input'],其他资金=dict(IF=context['futures'],北向={k:v for k,v in context['northbound'].items() if k!='raw_reported_value'}))
