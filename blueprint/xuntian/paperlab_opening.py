"""Bind the V2 research matcher to an authoritative PaperLab NativeBook.

This bridge owns no files or financial ledger. Its caller holds AccountStore's
writer lock and commits the resulting native state in that store's journal.
"""
from __future__ import annotations

from copy import deepcopy
import hashlib
from pathlib import Path

from . import opening, simulation, market, experience, contracts
from .opening import (SourceBoundOpeningSimulation, EvidenceBindings, RULE_FIELDS,
                      FEE_FIELDS, RISK_FIELDS, OBSERVED_REPLAY)
from .market import timestamp


_MODULES = (opening, simulation, market, experience, contracts)
_LOADED = {Path(m.__file__).name: hashlib.sha256(Path(m.__file__).read_bytes()).hexdigest()
           for m in _MODULES}
_LOADED[Path(__file__).name] = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()


class OpeningBridge:
    def __init__(self, paperlab_source):
        self.paperlab_source = str(Path(paperlab_source).resolve())

    def identity(self):
        current = {Path(m.__file__).name: hashlib.sha256(Path(m.__file__).read_bytes()).hexdigest()
                   for m in _MODULES}
        current[Path(__file__).name] = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
        if current != _LOADED:
            raise ValueError('OPENING_BRIDGE_SOURCE_CHANGED_REOPEN_REQUIRED')
        return {'model': opening.AUCTION_MODEL, 'sourceSHA256': current}

    def engine(self, book, payload, plan):
        spec = deepcopy(plan['openingConfig'])
        allowed = {'account_id', 'calendar', 'start_at', 'rules', 'fees', 'risk',
                   'clock_contract', 'evidence_sources', 'classification'}
        if set(spec) != allowed:
            raise ValueError('EXACT_OPENING_CONFIG_FIELDS_REQUIRED_NO_SEEDS_OR_MARKS')
        if spec['account_id'] != payload['accountId'] or spec['classification'] != payload['openingReplayClassification']:
            raise ValueError('OPENING_CONFIG_ACCOUNT_OR_CLASSIFICATION_MISMATCH')
        if timestamp(spec['start_at']) < timestamp(payload['createdAt']):
            raise ValueError('OPENING_CONFIG_PRECEDES_ACCOUNT_CREATION')
        prior = book.env.trading_dt.date().isoformat()
        if prior not in spec['calendar'] or payload['startDay'] not in spec['calendar']:
            raise ValueError('AUTHORITATIVE_NATIVE_CALENDAR_NOT_COVERED')
        e = SourceBoundOpeningSimulation(paperlab_source=self.paperlab_source,
                capital=payload['initialCapital'], **spec)
        # One authoritative book is posted. The constructor's empty temporary
        # book is discarded; no engine checkpoint or second account is persisted.
        e.book = book
        # Native bootstrap has a timezone-naive library day boundary. The store
        # records an aware creation clock, and subsequent commits a native clock.
        native_at = timestamp(payload.get('nativeClockAt', payload['createdAt']))
        book.env.calendar_dt = book.env.trading_dt = native_at
        e.clock = max(timestamp(spec['start_at']), native_at).isoformat()
        e.total_fees = payload['fees']
        e.trades = deepcopy(payload['trades'])
        e.peak_equity = max(payload.get('openingPeakEquity', payload['initialCapital']),
                            book.summary()['totalValue'])
        e.path[0]['account'] = e.state()
        return e

    def stage_policy(self, book, payload, plan, order):
        e = self.engine(book, payload, plan)
        intent = order['openingIntent']
        if (intent['id'] != order['id'] or intent['symbol'] != order['symbol']
                or intent['limit_price'] != order['limitPrice']
                or intent['execution_model'] != opening.AUCTION_MODEL):
            raise ValueError('ORDER_AND_FROZEN_OPENING_INTENT_MISMATCH')
        ready = timestamp(intent['decision_ready_at'])
        if not timestamp(plan['inputKnownAt']) <= ready <= timestamp(plan['decisionSavedAt']):
            raise ValueError('OPENING_DECISION_READY_OUTSIDE_FROZEN_DECISION_CLOCKS')
        registered = e.register_intent(intent)
        day = registered['entry_session']
        if day is not None and day != order['session']:
            raise ValueError('ORDER_SESSION_DIFFERS_FROM_FIXED_AUCTION_PLAN')
        day = day or order['session']
        packet = e._packet(intent['decision_ready_at'])
        resolver = EvidenceBindings(packet, observed=e.config['classification'] == OBSERVED_REPLAY)
        gaps = list(registered['opening_plan']['gaps'])
        gaps.extend(e._clock_gaps(resolver, ready, day))
        scope = {'symbol': order['symbol'], 'session': day,
                 'market': e.config['clock_contract'].get('market')}
        rule = e.config['rules'].get(order['symbol'], {}).get(day)
        gaps.extend(resolver.profile(rule, RULE_FIELDS, scope, ready))
        gaps.extend(resolver.profile(e.config['fees'], FEE_FIELDS,
                    {'account_id': payload['accountId'], 'market': scope['market']}, ready))
        gaps.extend(resolver.profile(e.config['risk'], RISK_FIELDS,
                    {'account_id': payload['accountId']}, ready))
        gaps.extend(resolver.profile(intent.get('acceptance'),
                    {'order_acceptance_verified': ('order_eligibility', 'boolean')},
                    {**scope, 'account_id': payload['accountId'], 'intent_id': order['id']}, ready))
        if e.config['fees'].get('commission_inclusions') != 'ALL_IN_BROKER_EXCHANGE_REGULATORY':
            gaps.append('COMPLETE_ACCOUNT_COMMISSION_COMPOSITION_UNKNOWN')
        visible = {s['id'] for s in packet['sources']}
        for ref in intent['judgment'].get('source_refs', []):
            if ref not in visible:
                gaps.append('JUDGMENT_SOURCE_UNAVAILABLE_AT_DECISION:' + str(ref))
        problem, _ = e._policy(intent, day, e._execution_at(day))
        if problem:
            gaps.append(problem)
        prior_day = book.env.trading_dt.date().isoformat()
        if day > prior_day:
            for position in book.summary()['positions']:
                symbol = position['symbol']
                actions = plan.get('stageCorporateActions', {}).get(symbol)
                gaps.extend(resolver.profile(actions,
                    {'status': ('corporate_actions', 'status'), 'from_session': ('corporate_actions', 'date'),
                     'through_session': ('corporate_actions', 'date')}, {'symbol': symbol}, ready))
                if (not actions or actions.get('status') != 'NO_ACTIONS_VERIFIED'
                        or actions.get('from_session', '9999') > prior_day
                        or actions.get('through_session', '') < day):
                    gaps.append(symbol + ':CROSS_DAY_STAGE_CORPORATE_ACTIONS_NOT_VERIFIED')
        if timestamp(intent['valid_until']) <= e._execution_at(day):
            gaps.append('INTENT_EXPIRED_AT_FIXED_AUCTION_EVENT')
        return e, sorted(set(gaps)), registered

    def execute(self, book, payload, plan, orders, request, processed_at):
        e = self.engine(book, payload, plan)
        # Inventory/cash come from the journal, never a copied scenario account.
        for order in orders:
            e.register_intent(order['openingIntent'])
            position = book.position(order['symbol'])
            delta = order['openingIntent']['target_quantity'] - int(position.quantity)
            if abs(delta) != order['quantity'] or ('BUY' if delta > 0 else 'SELL') != order['side']:
                raise ValueError('FROZEN_ORDER_TARGET_INVENTORY_CHANGED')
        book.proxy.calendar = [market.timestamp(d + 'T00:00:00+08:00').date()
                               for d in e.config['calendar']]
        prior_count = len(e.trades)
        result = e.execute_open(request['session'], request.get('quotes', []), request.get('capacities', []),
                    as_of=processed_at, packet=request.get('evidence_packet'),
                    corporate_actions=request.get('corporate_actions'))
        return e, result, e.trades[prior_count:]
