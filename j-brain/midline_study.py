"""#18-1: offline attribution and 20/60-session returns from existing J labels."""
from __future__ import annotations
import bisect
from collections import Counter, defaultdict
from datetime import datetime, time, timedelta
import json
import os
from pathlib import Path
import re

os.environ.setdefault('OPENBLAS_NUM_THREADS','1')
os.environ.setdefault('OMP_NUM_THREADS','1')
import numpy as np

from data_pipeline import HERE, WORK, TZ, UID, jsonl, read, stamp, write, trading_calendar

COST=.002
HORIZONS=(20,60)
SOURCE_END='2026-11-05'
MID=re.compile(r'中线|长线|长拿|长期持|配置|业绩|景气|订单验证|年线|估值|\d+\s*[pP][eE]')
SHORT=re.compile(r'短线|活仓|情绪|连板|首板|打板|板砸|炸板|一字|地板|反核|翘板|套利|隔夜|做\s*[tT]|[tT]\+0|ma\s*(?:5|10)\b|[五十]日线|同梯队|抱团|监管|二波|龙字辈|次新|轮动|分歧低吸|深水')


def next_open(at, calendar):
    at=stamp(at).astimezone(TZ)
    day=at.date().isoformat();i=bisect.bisect_left(calendar,day)
    if i<len(calendar) and calendar[i]==day and at.time()>=time(9,30):i+=1
    return calendar[i] if i<len(calendar) else None


def window_end(entry, horizon, calendar):
    i=bisect.bisect_left(calendar,entry)+horizon-1
    return calendar[i] if i<len(calendar) else None


def net_return(opening, closing, opened=True):
    return closing/opening-1-COST if opened else 0.


def provider_etf_bar(row):
    return dict(open=float(row['open_adj']),close=float(row['close_adj']),
                unadjusted_open=float(row['open']),unadjusted_close=float(row['close']),
                price_basis='provider复权OHLC比值，仅研究价格收益')


def month_interval(rows, key, replicates=2000):
    groups=defaultdict(list)
    for row in rows:
        if row.get(key) is not None:groups[row['end_day'][:7]].append(row[key])
    if len(groups)<5:
        return dict(months=len(groups),ci95=None,reason='少于5个结算月，不报可推广区间')
    blocks=list(groups.values());rng=np.random.default_rng(20261106);means=[]
    for _ in range(replicates):
        sample=[x for i in rng.integers(len(blocks),size=len(blocks)) for x in blocks[i]]
        means.append(float(np.mean(sample)))
    return dict(months=len(groups),ci95=np.quantile(means,[.025,.975]).tolist(),reason=None)


def load_actions():
    rows=[]
    for path in sorted((HERE/'labels').glob('????-??-??.json')):
        if path.stem>SOURCE_END:continue
        for i,action in enumerate(read(path)['动作'],1):
            rows.append(dict(action,ref=f'{path.stem}:{i}',label_day=path.stem))
    if len(rows)!=639:raise ValueError('本任务只复用已有639动作；来源已变，需核对范围')
    return rows


def classify(actions, review, native):
    """The manual review is source-side only and contains no market outcomes."""
    out=[];seen_ids={};seen_text=[]
    for row in actions:
        row=dict(row);decision=review.get(row['ref'],{})
        evidence=[native[s] for s in row.get('source_ids',[]) if s in native]
        body=' '.join(str(row.get(k) or '') for k in ('quote','how','reason'))
        mid=MID.search(body);short=SHORT.search(body)
        if decision.get('family'):
            family=decision['family'];why=decision['reason']
        elif mid and not short:
            family='中线持仓';why='原话或已有理由标注含'+mid[0]
        elif short and not mid:
            family='打板/低吸情绪';why='原话或已有买法标注含'+short[0]
        else:
            family='分类不出';why='理由不足或中短线语境混合'
        row.update(family=family,classification_reason=why,duplicate_of=decision.get('duplicate_of'))
        target=str(decision.get('symbol') or row.get('code') or row.get('stock') or '未明')
        identities=[(target,row['action'],s) for s in row.get('source_ids',[])]
        if not row['duplicate_of']:
            row['duplicate_of']=next((seen_ids[k] for k in identities if k in seen_ids),None)
        for e in evidence:
            text=re.sub(r'\s+','',e.get('text',''))
            if len(text)<5 or text.startswith('[图片'):continue
            at=stamp(e['time'])
            if not row['duplicate_of']:
                row['duplicate_of']=next((ref for t,a,s,g,tm,ref in seen_text
                    if ref!=row['ref'] and t==target and a==row['action'] and s==text and g!=e['gid'] and abs((at-tm).total_seconds())<=180),None)
            seen_text.append((target,row['action'],text,e['gid'],at,row['ref']))
        for k in identities:seen_ids.setdefault(k,row['ref'])
        row['self_buy']=bool(decision.get('self_buy')) and row['action']=='buy' and not row['duplicate_of']
        row['eligibility_reason']=decision.get('eligibility_reason','未纳入中线自述买入')
        row['review_symbol']=decision.get('symbol')
        if row['self_buy']:
            row['source_at']=max((stamp(native[s]['time']) for s in decision['execution_source_ids']),default=None).astimezone(TZ).isoformat()
        out.append(row)
    return out


def signals_from_rows(rows, calendar):
    grouped={}
    for row in rows:
        if row['family']!='中线持仓' or not row['self_buy']:continue
        entry=next_open(row['source_at'],calendar)
        symbol=row.get('review_symbol')
        key=(symbol or row['ref'],entry)
        if key not in grouped:
            grouped[key]=dict(symbol=symbol,stock=row.get('stock'),source_at=row['source_at'],entry_day=entry,
                              refs=[],source_rows=0,kind='ETF' if symbol and symbol[2:3] in ('1','5') else '股票' if symbol else '标的不明')
        g=grouped[key];g['refs'].append(row['ref']);g['source_rows']+=1
        g['source_at']=min(g['source_at'],row['source_at'])
    return list(grouped.values())


class Prices:
    def __init__(self):
        with np.load(WORK/'handoff/claude/daily_ohlc.npz',allow_pickle=False) as z:
            self.days=list(map(str,z['days']));self.symbols=list(map(str,z['symbols']))
            self.open=z['open'];self.close=z['close'];self.upper=z['upper'];self.volume=z['volume']
        self.di={d:i for i,d in enumerate(self.days)};self.sj={s:j for j,s in enumerate(self.symbols)}
        self.last=self.days[-1]
        index=[r for r in read(HERE/'data/index_daily.json') if r['symbol']=='SH000300']
        self.index={r['session']:r for r in index}
        path=WORK/'private/research/speaker-edge-20261105/scoring/market/sh588170.raw.json'
        values=read(path)['data']['sh588170']['qfqday']
        self.etfs={'SH588170':{r[0]:dict(open=float(r[1]),close=float(r[2])) for r in values}}
        import pandas as pd
        path=WORK/'tournament/midline19/bars.parquet'
        if path.exists():
            frame=pd.read_parquet(path,columns=['day','symbol','open','close','open_adj','close_adj'])
            for symbol,group in frame[frame.symbol.isin(['SH588170','SH588200','SH515050'])].groupby('symbol'):
                self.etfs[symbol]={r['day']:provider_etf_bar(r) for r in group.to_dict('records')}
        with np.load(WORK/'private/research/market-patterns-20261105/grid/inputs/total_mv.npz',allow_pickle=False) as z:
            self.caps=z['total_mv'];self.cd=list(map(str,z['dates']));self.cs=list(map(str,z['symbols']))
        self.cj={s:i for i,s in enumerate(self.cs)}

    def bar(self, symbol, day):
        if symbol in self.etfs:return self.etfs[symbol].get(day)
        if symbol not in self.sj or day not in self.di:return None
        t=self.di[day];j=self.sj[symbol]
        o=float(self.open[t,j]);c=float(self.close[t,j]);v=float(self.volume[t,j]);u=float(self.upper[t,j])
        if not all(np.isfinite([o,c,v])) or min(o,c,v)<=0:return None
        return dict(open=o,close=c,opening_limit=bool(np.isfinite(u) and u>0 and np.isclose(o,u,rtol=1e-6,atol=1e-8)))

    def peers(self, symbol, at):
        """Choose peers using only completed sessions before the actual statement."""
        at=stamp(at).astimezone(TZ);day=at.date().isoformat()
        limit=bisect.bisect_right(self.cd,day)-1
        if limit>=0 and self.cd[limit]==day and at.time()<time(15):limit-=1
        if limit<0 or symbol not in self.cj:return None,[]
        caps=self.caps[limit];target=float(caps[self.cj[symbol]])
        if not np.isfinite(target) or target<=0:return self.cd[limit],[]
        def band(s):return 30 if s.startswith('BJ') else 20 if s.startswith(('SH68','SZ30')) else 10
        indices=[j for j,s in enumerate(self.cs) if s!=symbol and band(s)==band(symbol) and np.isfinite(caps[j]) and caps[j]>0
                 and self.bar(s,self.cd[limit]) is not None]
        indices.sort(key=lambda j:(abs(np.log(float(caps[j])/target)),self.cs[j]))
        return self.cd[limit],[self.cs[j] for j in indices[:50]] if len(indices)>=50 else []


def evaluate(signals, market, calendar, horizons=HORIZONS):
    out=[];controls=[]
    for signal in signals:
        cap_day,peers=market.peers(signal['symbol'],signal['source_at']) if signal['kind']=='股票' else (None,[])
        for horizon in horizons:
            end=window_end(signal['entry_day'],horizon,calendar)
            row=dict(signal,horizon=horizon,end_day=end,status='ok',stock_net=None,index_excess=None,size_excess=None,
                     cap_day=cap_day,peers=len(peers),peer_missing=0,peer_cash=0)
            if end is None or end>market.last:row['status']='未到期'
            elif signal['symbol'] is None:row['status']='标的不明'
            else:
                first=market.bar(signal['symbol'],signal['entry_day']);last=market.bar(signal['symbol'],end)
                ib=market.index.get(signal['entry_day']);ie=market.index.get(end)
                if not first or not last:row['status']='缺行情'
                elif not ib or not ie:row['status']='缺指数'
                elif first.get('opening_limit'):row['status']='涨停开盘未买入'
                else:
                    row['stock_net']=net_return(first['open'],last['close'])
                    row['index_excess']=row['stock_net']-(ie['close']/ib['open']-1)
                    row.update(entry_open=first['open'],exit_close=last['close'],index_open=ib['open'],index_close=ie['close'],roundtrip_cost=COST)
                    if first.get('price_basis'):
                        row.update(price_basis=first['price_basis'],entry_unadjusted_open=first['unadjusted_open'],
                                   exit_unadjusted_close=last['unadjusted_close'])
                    if len(peers)==50:
                        net=[]
                        for peer in peers:
                            a=market.bar(peer,signal['entry_day']);b=market.bar(peer,end)
                            if a and a.get('opening_limit'):
                                row['peer_cash']+=1;net.append(0.)
                            elif not a or not b:row['peer_missing']+=1
                            else:net.append(net_return(a['open'],b['close']))
                        if not row['peer_missing']:
                            row['peer_net']=float(np.mean(net));row['size_excess']=row['stock_net']-row['peer_net']
                        controls.append(dict(refs=signal['refs'],horizon=horizon,cap_day=cap_day,symbol=signal['symbol'],peers=peers,
                                             missing=row['peer_missing'],cash=row['peer_cash']))
            out.append(row)
    return out,controls


def summarize(rows, key):
    valid=[r for r in rows if r.get(key) is not None]
    return dict(N=len(valid),hits=sum(r[key]>0 for r in valid),mean=float(np.mean([r[key] for r in valid])) if valid else None,
                **month_interval(valid,key))


def pct(x):return '—' if x is None else f'{100*x:+.2f}%'


def make_report(result):
    out=result['outcomes'];valid=[r for r in out if r['horizon']==20 and r['index_excess'] is not None]
    pooled=summarize(valid,'index_excess')
    conclusion=f'现有样本不支持提高J中线信号的加仓权重：成熟20日{pooled["N"]}个信号相对沪深300均值{pct(pooled["mean"])}、命中{pooled["hits"]}/{pooled["N"]}；60日尚无成熟样本。把握：低。'
    lines=[conclusion,'',
           '| 样本／期限 | 自述买入信号 | 可评／未到期 | 缺行情／标的不明 | 相对HS300净超额；命中率 | 相对同市值50股净超额；命中率 | 95%月块区间 |',
           '|---|---:|---:|---:|---|---|---|']
    selections=[('全部中线',20),('股票',20),('ETF',20),('标的不明',20),('全部中线',60)]
    for kind,horizon in selections:
        group=[r for r in out if r['horizon']==horizon and (kind=='全部中线' or r['kind']==kind)]
        a=summarize(group,'index_excess');b=summarize(group,'size_excess');statuses=Counter(r['status'] for r in group)
        def cell(s):
            return '—' if not s['N'] else f'{pct(s["mean"])}；{s["hits"]}/{s["N"]}（{100*s["hits"]/s["N"]:.0f}%）'
        ci='无可评样本' if not a['N'] else f'不可估：HS300仅{a["months"]}月块'+(f'、50股仅{b["months"]}月块' if b['N'] else '')
        lines.append(f'| {kind}／{horizon}日 | {len(group)} | {a["N"]}／{statuses["未到期"]} | {statuses["缺行情"]}／{statuses["标的不明"]} | {cell(a)} | {"不适用" if kind in ("ETF","标的不明") else cell(b)} | {ci} |')
    counts=result['unique_counts']
    assets=Counter({kind:len({r['symbol'] for r in valid if r['kind']==kind}) for kind in ('股票','ETF')})
    lines+=['',f'639条原动作去掉{result["duplicates"]}条重复后，打板/低吸情绪{counts["打板/低吸情绪"]}条、中线持仓{counts["中线持仓"]}条、分类不出{counts["分类不出"]}条；12条中线自述买入按“同标的、同一可执行开盘”合并为9个信号。成熟{len(valid)}个信号涉及{assets["股票"]}只股票和{assets["ETF"]}只ETF。仅持有、战绩回顾和同次交易截图不新增买入；龙头名字本身不足以确定该笔的中线理由。',
            '',f'口径：截至{result["asof"]}；在买入原话及必要的标的、理由说明出现后的下一开盘进入，第20/60个交易日收盘退出，信号等权，复权价格收益往返扣0.20%。50股按原话前已收盘时点的市值、相同涨跌幅制度选取最近50只其他股票，双方同扣费用。ETF仅报指数对照。95%区间按结算月份整块重抽，少于5个月块留空。',
            '', '范围：只复用已有52日标注，未补11个过滤日、未重跑一二日评估。新增现成ETF行情只补原先两项缺价结果，原抽取与去重不变；588170的1:3拆分发生在7/3，早于本批入场，旧两个复权收益比值与新表一致。ETF复权价不作实际成交价，也不宣称已验证全收益；另有1个方向未给具体标的。下一步只补既定信号新成熟端点。',
            '', '文件：midline_study.py；data/midline_review.json、data/midline_classified.json、data/midline_results.json；../tournament/midline19/bars.parquet。']
    (HERE/'reports/中线自述买入.md').write_text('\n'.join(lines)+'\n','utf8')


def complete_etf_gaps():
    result=read(HERE/'data/midline_results.json');market=Prices();calendar=trading_calendar();changed=[]
    for i,row in enumerate(result['outcomes']):
        if row['status']!='缺行情' or row['symbol'] not in ('SH588200','SH515050'):continue
        updated,_=evaluate([row],market,calendar,horizons=(row['horizon'],))
        if updated[0]['status']=='ok':result['outcomes'][i]=updated[0];changed.append(row['symbol'])
    result['summary']={f'{kind}-{h}':dict(statuses=dict(Counter(r['status'] for r in result['outcomes'] if r['kind']==kind and r['horizon']==h)),
                     index=summarize([r for r in result['outcomes'] if r['kind']==kind and r['horizon']==h],'index_excess'),
                     size=summarize([r for r in result['outcomes'] if r['kind']==kind and r['horizon']==h],'size_excess'))
                     for kind in ('股票','ETF','标的不明') for h in HORIZONS}
    write(HERE/'data/midline_results.json',result);make_report(result)
    print(json.dumps(dict(filled=changed,summary=result['summary']),ensure_ascii=False))


def main():
    actions=load_actions();native={r['gid']+':'+r['id']:r for r in jsonl(HERE/'data/chat_all.jsonl') if r['sender_uid']==UID}
    review=read(HERE/'data/midline_review.json');rows=classify(actions,review,native)
    calendar=trading_calendar();signals=signals_from_rows(rows,calendar)
    market=Prices();out,controls=evaluate(signals,market,calendar)
    raw=Counter(r['family'] for r in rows);unique=Counter(r['family'] for r in rows if not r['duplicate_of'])
    result=dict(asof=market.last,raw_counts=dict(raw),unique_counts=dict(unique),duplicates=sum(bool(r['duplicate_of']) for r in rows),
                signals=len(signals),self_buy_rows=sum(r['family']=='中线持仓' and r['self_buy'] for r in rows),
                outcomes=out,controls=controls,model_calls=0)
    result['summary']={f'{kind}-{h}':dict(statuses=dict(Counter(r['status'] for r in out if r['kind']==kind and r['horizon']==h)),
                     index=summarize([r for r in out if r['kind']==kind and r['horizon']==h],'index_excess'),
                     size=summarize([r for r in out if r['kind']==kind and r['horizon']==h],'size_excess'))
                     for kind in ('股票','ETF','标的不明') for h in HORIZONS}
    write(HERE/'data/midline_classified.json',rows);write(HERE/'data/midline_results.json',result)
    make_report(result)
    print(json.dumps({k:v for k,v in result.items() if k not in ('outcomes','controls')},ensure_ascii=False),flush=True)


if __name__=='__main__':
    import argparse
    parser=argparse.ArgumentParser();parser.add_argument('command',nargs='?',default='initial',choices=('initial','fill-etf'))
    if parser.parse_args().command=='fill-etf':complete_etf_gaps()
    else:main()
