"""Event and no-event questions using only the information available at issue time.

All dates are ISO trading dates.  Timestamps without offsets use Beijing time.
The disclosure window is fixed at the prior and current trading-day 20:10;
the actual publication cutoff separately limits what has become visible.
"""
from __future__ import annotations

from bisect import bisect_left
from collections import OrderedDict
from datetime import datetime, time, timedelta, timezone
import hashlib
import math
import random

import numpy as np
import pandas as pd


_BEIJING = timezone(timedelta(hours=8))
_CATEGORIES = frozenset({'回购', '业绩预增', '中标', '增持', '减持'})
_frame_owner = None
_frames = OrderedDict()


def _frame(market, day):
    """A small date cache also makes per-question settlement a frame lookup."""
    global _frame_owner
    if _frame_owner is not market:
        _frames.clear()
        _frame_owner = market
    if day in _frames:
        _frames.move_to_end(day)
        return _frames[day]
    try:
        frame = market.frame(day)
    except (KeyError, IndexError):
        return None
    if frame is None:
        return None
    _frames[day] = frame
    if len(_frames) > 8:
        _frames.popitem(last=False)
    return frame


def _valid_number(value, *, positive=False):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number) or (positive and number <= 0):
        return None
    return number


def _timestamp(value):
    if value is None:
        return None
    try:
        if isinstance(value, datetime):
            parsed = value
        else:
            parsed = datetime.fromisoformat(str(value).strip().replace('Z', '+00:00'))
    except (ValueError, TypeError):
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=_BEIJING)
    return parsed.astimezone(_BEIJING)


def _calendar_dates(market, day, horizon):
    calendar = market.calendar
    position = bisect_left(calendar, day)
    if position == len(calendar) or calendar[position] != day:
        return None, None
    entry = calendar[position + 1] if position + 1 < len(calendar) else None
    end = calendar[position + horizon] if position + horizon < len(calendar) else None
    return entry, end


def _as_records(events):
    if hasattr(events, 'to_dict'):
        return events.to_dict('records')
    return events


def _cap_bin(cap):
    if cap < 50:
        return '<50亿'
    if cap < 200:
        return '50–200亿'
    return '≥200亿'


def _native(value):
    if isinstance(value, dict):
        return {str(k): _native(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_native(v) for v in value]
    if value is None:
        return None
    if isinstance(value, np.generic):
        value = value.item()
    if pd.isna(value):
        return None
    if isinstance(value, datetime):
        return value.isoformat()
    return value


def _event_window(market, day, events, cutoff):
    disclosure_end = datetime.combine(datetime.fromisoformat(day).date(), time(20, 10), _BEIJING)
    actual_cutoff = _timestamp(cutoff) if cutoff is not None else disclosure_end
    if actual_cutoff is None or not disclosure_end <= actual_cutoff < disclosure_end.replace(hour=9, minute=0) + timedelta(days=1):
        raise ValueError('cutoff must fall between signal-day 20:10 and next-day 09:00')
    index = bisect_left(market.calendar, day)
    previous = (datetime.combine(datetime.fromisoformat(market.calendar[index - 1]).date(), time(20, 10), _BEIJING)
                if index else disclosure_end.replace(hour=0, minute=0) - timedelta(microseconds=1))
    by_symbol = {}
    for event in _as_records(events):
        symbol = _native(event.get('symbol'))
        category = _native(event.get('category'))
        visible = _timestamp(_native(event.get('visible_at')))
        source = _native(event.get('source'))
        disclosed = (_timestamp(source['disclosure_at']) if isinstance(source, dict) and 'disclosure_at' in source
                     else visible)
        if (not symbol or not category or visible is None or disclosed is None or
                not previous < disclosed <= disclosure_end or not disclosed <= visible <= actual_cutoff):
            continue
        # All visible events exclude a stock from the no-event control, even
        # when its category does not produce an event question.
        group = by_symbol.setdefault(str(symbol), [])
        ident = _native(event.get('id'))
        group.append({'category': str(category), 'id': str(ident) if ident is not None else '',
                      'visible_at': visible.isoformat(), 'source': source})
    return by_symbol


def event_questions(market, day, events, cutoff=None):
    """Yield JSON-ready event questions and up to 50 deterministic controls.

    Event subjects must have a usable signal-day price and capitalization.
    An opening-price question needs no peers.  A five-day question is emitted
    only when 50 other same-date eligible stocks can be fixed as peers.
    """
    position = bisect_left(market.calendar, day)
    if position >= len(market.calendar) or market.calendar[position] != day:
        return
    frame = _frame(market, day)
    if frame is None or frame.empty:
        return
    visible = _event_window(market, day, events, cutoff)
    caps = frame['cap_yi'].to_numpy(dtype=float)
    closes = frame['close'].to_numpy(dtype=float)
    volumes = frame['volume'].to_numpy(dtype=float)
    mask = np.isfinite(caps) & (caps > 0) & np.isfinite(closes) & (closes > 0) & np.isfinite(volumes) & (volumes > 0)
    symbols = np.asarray(frame.index, dtype=str)[mask]
    values = caps[mask]
    # A stable symbol tie-break makes both peer selection and random control
    # sampling independent of the incoming DataFrame's row order.
    order = np.lexsort((symbols, values))
    ordered_symbols, ordered_caps = symbols[order], values[order]
    ranks = {symbol: i for i, symbol in enumerate(ordered_symbols)}
    known = set(ranks)
    subjects = sorted(s for s, items in visible.items() if s in known and any(e['category'] in _CATEGORIES for e in items))
    controls = sorted(known.difference(visible))
    seed = int.from_bytes(hashlib.sha256(('event-control:' + day).encode()).digest()[:8], 'big')
    random.Random(seed).shuffle(controls)
    controls = controls[:50]

    def peers(symbol):
        if len(ordered_symbols) < 51:
            return None
        i = ranks[symbol]
        lo, hi = max(0, i - 50), min(len(ordered_symbols), i + 51)
        candidates = [(abs(math.log(float(ordered_caps[j]) / float(ordered_caps[i]))), str(ordered_symbols[j]))
                      for j in range(lo, hi) if j != i]
        return [s for _, s in sorted(candidates)[:50]]

    def make(symbol, category, all_categories, ids, event_details, control):
        row = frame.loc[symbol]
        cap = float(row['cap_yi'])
        features = {'category': category, 'categories': all_categories, 'cap_yi': cap, 'cap_bin': _cap_bin(cap),
                    'industry': _native(row.get('industry')), 'band': _native(row.get('band')),
                    'board_height': _native(row.get('board_height')), 'event_ids': ids,
                    'events': event_details, 'control': control}
        if '回购' in all_categories:
            features['paper_rules'] = ['buyback_20d']
        if not control:
            entry, end = _calendar_dates(market, day, 1)
            yield {'family': 'event', 'template': 'open_above_prev_close_2pct', 'subject': symbol,
                   'text': f'{symbol} 下一交易日开盘较当日昨收上涨超过2%吗？', 'horizon': 1,
                   'rule': {'metric': 'open_above_prev_close', 'subject': symbol, 'signal_day': day,
                            'entry_day': entry, 'resolve_day': end, 'horizon': 1, 'threshold': .02},
                   'features': features}
        selected = peers(symbol)
        if selected is None:
            return
        entry, end = _calendar_dates(market, day, 5)
        yield {'family': 'event', 'template': 'outperform_size50_5d', 'subject': symbol,
               'text': f'{symbol} 下一交易日开盘至第5个交易日收盘，扣0.2%后跑赢同市值50股吗？',
               'horizon': 5, 'rule': {'metric': 'outperform_size50', 'subject': symbol, 'signal_day': day,
                                     'entry_day': entry, 'resolve_day': end, 'horizon': 5,
                                     'fee': .002, 'peer_symbols': selected}, 'features': features}

    for symbol in subjects:
        items = [e for e in visible[symbol] if e['category'] in _CATEGORIES]
        categories = sorted({e['category'] for e in items})
        category = categories[0] if len(categories) == 1 else '多事件'
        ids = sorted({e['id'] for e in items if e['id']})
        details = sorted(items, key=lambda e: (e['category'], e['id'], e['visible_at']))
        yield from make(symbol, category, categories, ids, details, False)
    for symbol in controls:
        yield from make(symbol, '无事件', [], [], [], True)


def resolve_event(market, day, rule):
    """Resolve one event question as 0/1, ``void``, or ``pending``.

    ``day`` is the as-of trading date.  Both the subject and opened peers pay
    0.2% round trip.  A peer opening at its upper limit keeps its weight in cash;
    missing quotes remain pending, and the original 50 peers never change.
    """
    metric = rule.get('metric')
    if metric not in ('open_above_prev_close', 'outperform_size50'):
        return 'void'
    subject = rule.get('subject')
    signal_day = rule.get('signal_day')
    if not subject or not signal_day:
        return 'void'
    horizon = 1 if metric == 'open_above_prev_close' else 5
    entry_day, end_day = _calendar_dates(market, signal_day, horizon)
    if entry_day is None or end_day is None or day < end_day:
        return 'pending'
    if rule.get('entry_day') not in (None, entry_day) or rule.get('resolve_day') not in (None, end_day):
        return 'void'
    entry = _frame(market, entry_day)
    if entry is None or subject not in entry.index:
        return 'pending'
    row = entry.loc[subject]
    opening = _valid_number(row.get('open'), positive=True)
    if opening is None:
        return 'pending'
    if metric == 'open_above_prev_close':
        previous = _valid_number(row.get('prev_close'), positive=True)
        if previous is None:
            return 'pending'
        return int(opening / previous > 1 + float(rule.get('threshold', .02)))
    upper = _valid_number(row.get('upper'), positive=True)
    if upper is None:
        return 'pending'
    if opening >= upper or math.isclose(opening, upper, rel_tol=1e-7, abs_tol=1e-9):
        return 'void'
    peers = rule.get('peer_symbols')
    if not isinstance(peers, list) or len(peers) != 50 or len(set(peers)) != 50 or subject in peers:
        return 'void'
    end = _frame(market, end_day)
    if end is None or subject not in end.index:
        return 'pending'
    close = _valid_number(end.loc[subject].get('close'), positive=True)
    if close is None or not set(peers).issubset(entry.index):
        return 'pending'
    peer_entry = entry.reindex(peers)
    peer_open = peer_entry['open'].to_numpy(dtype=float)
    peer_upper = peer_entry['upper'].to_numpy(dtype=float)
    if not (np.isfinite(peer_open).all() and (peer_open > 0).all() and
            np.isfinite(peer_upper).all() and (peer_upper > 0).all()):
        return 'pending'
    blocked = (peer_open >= peer_upper) | np.isclose(peer_open, peer_upper, rtol=1e-7, atol=1e-9)
    peer_close = end.reindex(peers)['close'].to_numpy(dtype=float)
    if not (np.isfinite(peer_close[~blocked]).all() and (peer_close[~blocked] > 0).all()):
        return 'pending'
    fee = float(rule.get('fee', .002))
    returns = np.zeros(50, dtype=float)
    returns[~blocked] = peer_close[~blocked] / peer_open[~blocked] - 1 - fee
    subject_net = close / opening - 1 - fee
    peer_return = float(np.mean(returns))
    return int(subject_net > peer_return)
