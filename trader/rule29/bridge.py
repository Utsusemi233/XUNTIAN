"""Translate the new rule packet into the existing rule_trader candidate API."""
from dataclasses import asdict
from copy import deepcopy
from .engine import BUY_TYPES,exit_contract

ENTRY_TYPES=dict(zip(BUY_TYPES,('尾盘买/低吸套利','分歧低吸','主升趋势','打板/接力','中线好价格')))
ENTRY_TYPES[BUY_TYPES[5]]='打板/接力'


def trader_candidates(candidates,parameters,*,selected_parameter_id,mode='observe',policy_version='29-stock-opportunity-v1'):
    """Astra passes the dated selected packet; no account or file is touched.

    observe retains watch candidates. paper submits measured, ready entries
    to the existing rule_trader. Performance status is preserved separately.
    The actual ledger still owns liquidity, concentration and T+1 checks.
    """
    if mode not in ('observe','paper'):raise ValueError('Unknown bridge mode')
    rows=[]
    for c in candidates:
        if c.get('parameter_id') not in (None,selected_parameter_id):continue
        kind=c.get('buy_type')
        if kind not in ENTRY_TYPES:continue
        ready=bool(c.get('ready'))
        runtime_supported=c['symbol'].startswith(('SH','SZ'))
        rules={}
        if kind==BUY_TYPES[1]:
            # Ledger's completed-session count includes the entry session.
            rules['max_holding_sessions']=parameters.reversal_sessions+1
        if kind==BUY_TYPES[4]:
            # policy29 supplies ma250 only when this key is absent. An explicit
            # None uses Ledger's existing "no numeric rule" normalization;
            # the dated structural predicate remains in exit_conditions.
            rules['close_below_field']=None
        rows.append(dict(symbol=c['symbol'],kind='stock',instrument_kind='stock',
            sleeve='short' if kind in (BUY_TYPES[0],BUY_TYPES[1],BUY_TYPES[3],BUY_TYPES[5]) else 'medium',
            pattern_id='rule29-mainrise-trend' if kind==BUY_TYPES[2] else 'rule29-'+str(BUY_TYPES.index(kind)),
            policy_version=policy_version,entry_type=ENTRY_TYPES[kind],
            buy_type=kind,
            theme_id=c['sector_id'],mainline_state=c['mainline_state'],
            action='buy',target_weight=.12,limit_price=c.get('entry_limit'),order_type='limit',execution_window='any',
            eligible=ready and runtime_supported,watch_only=mode=='observe' or not ready or not runtime_supported,
            parameter_id=selected_parameter_id,exit_rules=rules,exit_contract=exit_contract(kind,parameters),
            exit_conditions=dict(deepcopy(c.get('exit_conditions') or {}),parameters=asdict(parameters)),
            exit_plan=str(exit_contract(kind,parameters)),references=[],
            source_refs=[c.get('entry_evidence') or 'rule29 dated source packet'],
            reason='主线、辨识度、财务和买入类型的已测日线条件',
            adoption_scope='daily_rule_packet; intraday worker and runtime data wiring remain caller-owned',
            runtime_missing=None if runtime_supported else 'current ledger symbol adapter lacks BJ support'))
        if c.get('execution') is not None:rows[-1]['execution']=deepcopy(c['execution'])
        if c.get('measured_setup') is not None:rows[-1]['rule29_setup']=deepcopy(c['measured_setup'])
    return rows
