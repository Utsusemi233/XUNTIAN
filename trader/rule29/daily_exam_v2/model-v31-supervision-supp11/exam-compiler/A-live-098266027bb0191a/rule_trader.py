"""Fixed playbook comparator. No probability-to-position or model call."""
import copy

from .ledger import execution_permissions
from . import policy29

DEFAULT_WEIGHT=dict(core=.3,medium=.1,short=.05,trial=.01)


def propose_actions(context,*,short_ready=False):
    """Same dated candidate packet as Pro; sort by pattern_id then symbol.

    Existing positions persist unless a core allocation setup supplies a target,
    or a shared close exit / hard risk reduction applies.
    Candidate weights are fixed playbook inputs, never ranked by forecast p.
    """
    account=context['account'];permissions=execution_permissions(context,short_ready=short_ready)
    cards=permissions['active_cards'];env=context.get('environment_cell')
    actions={};selected=set()
    current={(p['sleeve'],p['symbol']):p['market_value']/account['known_equity'] for p in account.get('positions',[])}
    for p in account.get('positions',[]):
        refs=next((l['origin'].get('references',[]) for l in account.get('lots',[]) if
            (l['sleeve'],l['symbol'])==(p['sleeve'],p['symbol'])),[])
        actions[p['sleeve'],p['symbol']]=dict(symbol=p['symbol'],sleeve=p['sleeve'],action='hold',
            target_weight=p['market_value']/account['known_equity'],reason='规则交易员：沿用持仓和既有退出条件',
            basis='previous_decision',references=refs)
        if policy29.active(context) and context.get('rule29'):
            from .rule29_context import closed_facts_for
            actions[p['sleeve'],p['symbol']]['closed_rule_exit_facts']=[dict(origin_order_id=l['origin']['id'],
                **closed_facts_for(context,l.get('exit_origin',l['origin']))) for l in account.get('lots',[])
                if (l['sleeve'],l['symbol'])==(p['sleeve'],p['symbol'])]
    candidates=[copy.deepcopy(c) for c in context.get('candidates',[]) if c.get('eligible') is not False]
    if policy29.active(context):
        # #29-5 supplies the new entry-dependent rule triggers. Old allocation
        # and fixed-stop candidates are observations, not a substitute strategy.
        for c in sorted(candidates,key=lambda r:(str(r['pattern_id']),r['symbol'])):
            if c.get('watch_only') or c.get('rule_ready') is False or c.get('policy_version')!=policy29.VERSION:continue
            if c.get('role') in ('allocation_switch','allocation_overlay'):continue
            if c.get('entry_type') not in policy29.ENTRY_EXITS:continue
            if policy29.is_etf(c['symbol']) and not c.get('etf_reason'):continue
            key=c['sleeve'],c['symbol']
            if key in actions:continue
            a=policy29.normalize_action(c)
            a.update(action=c.get('action','buy'),target_weight=float(c.get('target_weight',.1)),
                reason=c.get('reason','规则交易员：'+c['pattern_id']),references=c.get('references',[]))
            actions[key]=a
        return list(actions.values())
    switches=[c for c in candidates if c['sleeve']=='core' and c.get('role')=='allocation_switch']
    expanded=[]
    for c in candidates:
        kind=c.get('action','buy')
        if kind=='reduce_core_cap':continue  # Ledger's persistent cap covers every core asset.
        if kind=='restore_core_cap':
            if switches:continue
            held={a:w for (sl,a),w in current.items() if sl=='core'}
            if held:
                total=sum(held.values())
                expanded.extend(dict(c,symbol=a,action='set_target',target_weight=c['target_weight']*w/total) for a,w in held.items())
                continue
            c['action']='set_target'
        expanded.append(c)
    if switches:
        chosen=sorted(switches,key=lambda r:(str(r['pattern_id']),r['symbol']))[0]
        for sl,asset in current:
            if sl=='core' and asset!=chosen['symbol']:
                expanded.append(dict(chosen,symbol=asset,action='sell',target_weight=0.))
    for c in sorted(expanded,key=lambda r:(str(r['pattern_id']),r['symbol'])):
        if c.get('eligible') is False:continue
        sl=c['sleeve'];asset=c['symbol'];key=sl,asset
        if key in selected or key in actions and sl!='core':continue
        if sl=='short' and not (short_ready and c.get('usable') and c.get('env_cell')==env):continue
        if sl=='medium':
            card=cards.get(c.get('card_id'),{})
            if not card.get('active',True) or asset not in card.get('symbols',[]):continue
            state=card.get('status',card.get('state'))
            if state!='参与' and not (state=='等好价格' and c.get('setup')=='goodprice'):continue
        if sl=='core' and asset not in ('SH510300','SH515080'):continue
        refs=copy.deepcopy(c.get('references',[]))
        if not refs:
            refs=[dict(qid=q['qid'],forecaster_id=name,prob=p) for q in context.get('questions',[])
                  if q.get('subject')==asset for name,p in sorted(q['probabilities'].items())]
        a=copy.deepcopy(c)
        kind=c.get('action','buy')
        target=c.get('target_weight',c.get('position_weight',DEFAULT_WEIGHT[sl]))
        if kind=='set_target':
            old=current.get(key,0.)
            kind='hold' if abs(float(target)-old)<1e-10 else 'reduce' if float(target)<old else 'add' if old else 'buy'
        if kind=='sell':target=0.
        a.update(action=kind,target_weight=float(target),
            reason='规则交易员：当前环境触发 '+c['pattern_id'],basis='pattern:'+c['pattern_id'],references=refs)
        actions[key]=a;selected.add(key)
    return list(actions.values())


def benchmark_actions(portfolio_id):
    asset={'benchmark-510300':'SH510300','benchmark-515080':'SH515080'}[portfolio_id]
    return [dict(symbol=asset,sleeve='core',action='buy',target_weight=1.,
        reason='ETF买入持有对照；同一开盘撮合、费用和公司行动口径',references=[])]
