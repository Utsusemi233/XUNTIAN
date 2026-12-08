"""Join the initial Pro cards to local price observations and original citations."""
from bisect import bisect_left, bisect_right
from datetime import datetime
import json
import math
from pathlib import Path
import re
import sys

import pandas as pd

from card_materials import HERE, WORK, PRIVATE, TZ, write


def build():
    out = HERE / 'cards/active.json'
    if out.exists():
        return dict(status='already_published', path=str(out))
    data = json.loads((PRIVATE / 'model-output.json').read_text('utf8'))
    records = {r['ref']: r for r in json.loads((PRIVATE / 'source-records.json').read_text('utf8'))}
    cards = data.get('cards', [])
    if not 0 < len(cards) <= 8:
        raise ValueError('expected one to eight cards')
    sys.path.insert(0, str(WORK / 'tournament'))
    from market import Market
    from long_inputs import CSRC_TO_INDEX
    now = datetime.now(TZ)
    market = Market('forward', as_of=now)
    as_of = '2026-11-05'
    frame = market.frame(as_of)
    industries = pd.read_csv(WORK / 'private/research/market-patterns-20261105/inputs/industry-2026-09-28.csv')
    names = {}
    for row in industries.itertuples():
        if row.symbol in frame.index:
            names.setdefault(row.name, []).append(row.symbol)
    mentioned = pd.read_csv(WORK / 'handoff/claude/j_mentioned_codes.csv')
    for row in mentioned.to_dict('records'):
        for name in str(row.get('匹配词','')).split('/'):
            if row['code'] in frame.index:
                names.setdefault(name, []).append(row['code'])
    index_prices = pd.read_parquet(WORK / 'tournament/midline19/bars.parquet')
    benchmark = index_prices.loc[index_prices.symbol.eq('SH000300')].set_index('day').close
    calendar = [d for d in market.calendar if d <= as_of]
    price_rows = []
    ids = set()
    for card in cards:
        cid = card['card_id']
        if not re.fullmatch('[a-z0-9-]+', cid) or cid in ids:
            raise ValueError('invalid or duplicate card id')
        ids.add(cid)
        citations = []
        for ref in card['source_refs']:
            source = records[ref['ref']]
            ref = dict(ref)
            if ref['quote'] not in source['text']:
                # The model may omit a nonbreaking space. Recover only the exact
                # original span, permitting whitespace differences and no other edits.
                compact = re.sub(r'\s+', '', ref['quote'])
                match = re.search(r'\s*'.join(re.escape(c) for c in compact), source['text']) if compact else None
                if match is None:
                    raise ValueError('citation not in original: ' + cid)
                ref['quote'] = match.group(0)
            citations.append(dict(**ref, published_at=source['published_at'],
                                  source_file=str(WORK/'handoff/claude/chat_all.jsonl'),
                                  message_refs=source['originals']))
        if not citations:
            raise ValueError('card has no original citation')
        first = min(datetime.fromisoformat(r['published_at'].replace('Z','+00:00')).astimezone(TZ) for r in citations)
        day = first.date().isoformat()
        pos = bisect_right(calendar, day) if first.hour >= 15 else bisect_left(calendar, day)
        anchor = calendar[pos-1]
        recent = calendar[-21]  # 20 completed session intervals ending at the cutoff.
        anchor_frame, recent_frame = market.frame(anchor), market.frame(recent)
        symbols, unresolved = [], []
        company_names = sorted({n for link in card['beneficiary_chain'] for n in link['company_names']})
        for name in company_names:
            matches = sorted(set(names.get(name, [])))
            if len(matches) == 1:
                symbols.append(matches[0])
            else:
                unresolved.append(name)
        symbols = sorted(set(symbols))
        observations = []
        for symbol in symbols:
            close = float(frame.at[symbol,'close'])
            a = float(anchor_frame.at[symbol,'close']) if symbol in anchor_frame.index else math.nan
            b = float(recent_frame.at[symbol,'close']) if symbol in recent_frame.index else math.nan
            r = close/a-1 if math.isfinite(a) and a > 0 and math.isfinite(close) else None
            r20 = close/b-1 if math.isfinite(b) and b > 0 and math.isfinite(close) else None
            bench = float(benchmark.loc[as_of]/benchmark.loc[anchor]-1) if anchor in benchmark.index else None
            bench20 = float(benchmark.loc[as_of]/benchmark.loc[recent]-1) if recent in benchmark.index else None
            row = dict(card_id=cid,symbol=symbol,anchor_day=anchor,end_day=as_of,
                       return_since_first_material=r,excess_hs300_since_first_material=None if r is None or bench is None else r-bench,
                       recent20_start=recent,return_20d=r20,excess_hs300_20d=None if r20 is None or bench20 is None else r20-bench20)
            observations.append(row);price_rows.append(row)
        card.update(source_refs=citations,symbols=symbols,unmapped_company_names=unresolved,
                    industries=sorted({str(frame.at[s,'industry']) for s in symbols}),
                    industry_indices=sorted({CSRC_TO_INDEX.get(str(frame.at[s,'industry'])[:3]) for s in symbols} - {None}),
                    as_of=as_of,available_at=now.isoformat(),created_at=now.isoformat(),
                    latest_material_at=max(r['published_at'] for r in citations),
                    source_kind='J转发/长消息中的产业主张，不等于J本人荐股',
                    contains_private_jin_material=False,
                    state_history=[dict(at=now.isoformat(),status=card['status'],reason=card['state_reason'])],
                    priced_in=dict(measure='实际复权价格反馈，不是估值消化比例或投资收益',
                        anchor_policy='首篇引用发送前最近收盘；盘后发送取当日收盘；最近20个交易区间另列',
                        valuation_fraction=None,valuation_gap='缺未来现金流和一致预期，无法量化基本面已反映比例',
                        prices=observations))
        if card['status'] not in ('观察','参与','等好价格','撤回'):
            raise ValueError('invalid state')
        # All prices end at the declared cutoff; no subsequent result is present.
        if any(r['end_day'] > as_of for r in observations):
            raise ValueError('future price')
    out.parent.mkdir(parents=True, exist_ok=True)
    for card in cards:
        front = {k:card[k] for k in ('card_id','status','symbols','industries','available_at')}
        text = '---\n' + '\n'.join(k+': '+json.dumps(v,ensure_ascii=False) for k,v in front.items()) + '\n---\n\n'
        text += '# '+card['theme']+'\n\n'+card['state_reason']+'\n\n'
        text += '**变化（材料主张，未独立核验）**：'+card['change']+'\n\n**推演**：'+card['thesis']+'\n\n'
        text += '**受益链**\n\n'+'\n'.join(f"- {r['order']}阶：{r['mechanism']}；{', '.join(r['company_names']) or '公司待定'}" for r in card['beneficiary_chain'])+'\n\n'
        text += '**已反映多少**：实际价格反馈如下；不以涨幅推定估值消化比例。截止2026-11-05。\n\n'
        text += '|标的|首篇前收盘至今|同期相对沪深300|最近20日|\n|---|---:|---:|---:|\n'
        fmt = lambda x: '缺价' if x is None else f'{x:+.2%}'
        for row in card['priced_in']['prices']:
            text += '|'+row['symbol']+'|'+fmt(row['return_since_first_material'])+'|'+fmt(row['excess_hs300_since_first_material'])+'|'+fmt(row['return_20d'])+'|\n'
        text += '\n**路标**\n\n'+'\n'.join('- '+x for x in card['milestones'])+'\n\n**撤回条件**\n\n'+'\n'.join('- '+x for x in card['withdraw_if'])+'\n\n'
        text += '**来源**\n\n'+'\n'.join(f"- {r['published_at']}，原件编号 {r['ref']}：{r['quote']}" for r in card['source_refs'])+'\n\n'
        text += '**缺项**：'+'；'.join(card.get('missing',[])+(['未映射公司：'+', '.join(card['unmapped_company_names'])] if card['unmapped_company_names'] else []))+'\n\n'
        text += '**状态日志**：'+card['created_at']+' → '+card['status']+'；'+card['state_reason']+'\n'
        (out.parent/(card['card_id']+'.md')).write_text(text, encoding='utf8')
    pd.DataFrame(price_rows).to_csv(out.parent/'price-feedback.csv',index=False,encoding='utf-8-sig')
    result = dict(as_of=as_of,available_at=now.isoformat(),cards=cards,model='mimo-v2.6-pro',
                  source_file=str(WORK/'handoff/claude/chat_all.jsonl'),
                  source_mapping=str(PRIVATE/'source-records.json'),excluded=data.get('excluded',[]))
    write(out, result)
    return dict(status='published',cards=len(cards),price_rows=len(price_rows),path=str(out),
                states={s:sum(c['status']==s for c in cards) for s in ('观察','参与','等好价格','撤回')})


if __name__ == '__main__':
    print(json.dumps(build(),ensure_ascii=False))
