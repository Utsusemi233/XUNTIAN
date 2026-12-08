"""Training-only candidate/filter trace; no simulate, fitting or exam replay."""
from collections import Counter
from datetime import datetime
import bisect
import json

import numpy as np
import pandas as pd

from revised_exam import prepare,OUT
from kpl_exam import WORK,PAIRS,financial_panel,tag_tokens,save_json,HERE
from tag_sources import history_packet,TZ
from observation_states import reconstruct
from types import SimpleNamespace
from engine import crossed_limit


def run(*,start='2021-01-01',end='2023-12-31',out=OUT,bundle=None,packets=None):
    out.mkdir(parents=True,exist_ok=True);stem=f'candidate-diagnosis-{start[:4]}-{end[:4]}'
    output=out/(stem+'.json')
    if output.exists():return json.loads(output.read_text('utf8'))
    b=bundle if bundle is not None else prepare(frozen_diagnosis=True);days=b['days'];symbols=b['symbols'];D=b['data'];N=len(symbols)
    end_index=bisect.bisect_right(days,end);span=days[:end_index]
    previous=np.vstack([np.full(N,np.nan),D['close'][:-1]])
    if packets is None:packets,_=history_packet(WORK,datetime.now(TZ),span[-1],tag_tokens)
    finance=financial_panel(span,symbols)
    topic_ids={s:i for i,s in enumerate(b['topics'])};symbol_ids={s:j for j,s in enumerate(symbols)}
    counts=Counter();rows=[]
    excluded={'SZ000333','SZ000921','SH600060','SH600336','SH600261'}
    def collect(t,day,latest,facts,results,metrics,leaders,ret,up,valid):
        if not start<=day<=end:return
        for tag,f in facts.items():
            k=topic_ids[tag];members=set(f['member_symbols']);current=leaders[tag]
            prior=int(b['short_theme_leader'][t-1,k]) if t else -1
            choices=[('current_largest_mover',current),('previous_day_leader',prior)]
            for pi,result in enumerate(results[tag]):
                active=result['state'] in ('启动','主升','分歧') and result['confirmation'] in ('observed','observed_proxy')
                for role,j in choices:
                    prefix=f'{pi}:{role}'
                    counts[prefix+':all_pools']+=1
                    if not active:
                        counts[prefix+':first_fail_mainline_state_or_missing']+=1;continue
                    counts[prefix+':active_pool']+=1
                    s=symbols[j] if j>=0 else None;item=latest.get(s[2:]) if s else None
                    member=bool(s and s in members and item and item['signal_label_usable'])
                    finance_ok=bool(member and finance[t,j]==1)
                    exclusion=bool(member and (s in excluded or any(x in ('家电','家用电器') for x in item['tags'])))
                    negative=bool(member and ret[j]<0)
                    touch=bool(member and ((D['low'][t,j]<=b['ma5'][t,j]<=D['close'][t,j]) or
                        (D['low'][t,j]<=b['ma10'][t,j]<=D['close'][t,j])))
                    listing=bisect.bisect_left(days,item['membership_day']) if member else None
                    height=int(max(b['height'][t,j],b['height'][listing,j])) if member else None
                    flags=[('previous_leader_not_current_member',member),('financial_gate',finance_ok),
                        ('fixed_existing_exclusion',not exclusion),('three_plus_requires_board_trigger',height is not None and height<3),
                        ('requires_negative_daily_return',negative),('MA5_MA10_touch_and_reclaim',touch)]
                    first=next((name for name,ok in flags if not ok),None)
                    if first:counts[prefix+':first_fail_'+first]+=1
                    else:counts[prefix+':setup_pass_before_unsupported_N']+=1
                    rank=int(b['short_theme_rank'][t,k]);ratio=float(b['volume_ratio'][t]);pooling=result['state']=='主升' and f['share_rising'] is True
                    volume_ok=bool(np.isfinite(ratio) and (ratio>=.8 or pooling))
                    next_cross=None
                    if member and t+1<len(days):
                        price=round(float(D['close'][t,j]/D['factor'][t+1,j]),2)
                        raw=b['raw'];sealed=raw['low'][t+1,j]>=raw['upper'][t+1,j]-.005 and raw['high'][t+1,j]<=raw['upper'][t+1,j]+.005
                        next_cross=crossed_limit('buy',price,raw['low'][t+1,j],raw['high'][t+1,j],.01,sealed=sealed)
                    if not first:
                        counts[prefix+':unsupported_N3_pass']+=rank<=3
                        counts[prefix+':unsupported_N5_pass']+=rank<=5
                        counts[prefix+':volume_pass_reference_band_08']+=volume_ok
                        counts[prefix+':next_session_price_cross_pass']+=bool(next_cross)
                    rows.append(dict(day=day,pair=pi,startup_confirmation=PAIRS[pi][0],retreat_share_drop=PAIRS[pi][1],
                        tag=tag,recognition_role=role,symbol=s,same_as_current=j==current,
                        mainline_state=result['state'],confirmation=result['confirmation'],current_member=member,
                        listing_age_sessions=item.get('listing_age_sessions') if item else None,
                        day_return=float(ret[j]) if member else None,financial_pass=finance_ok,
                        financial_status=int(finance[t,j]) if member else None,
                        signal_or_listing_height=height,MA_touch_reclaimed=touch,requires_negative=negative,
                        first_fail=first,setup_pass_before_unsupported_N=first is None,theme_amount_share_rank=rank,
                        unsupported_N3_would_reject=rank>3,unsupported_N5_would_reject=rank>5,
                        volume_reference_ratio=ratio,volume_reference_pass=volume_ok,next_session_price_cross=next_cross))
    final=pd.DataFrame({k:D[k][end_index-1] for k in ('open','high','low','close','upper','lower','factor','amount')},index=symbols)
    final['prev_close']=previous[end_index-1]
    m=SimpleNamespace(symbols=symbols,_dates={d:t for t,d in enumerate(days)},data=D,_prev=previous)
    reconstruct(m,packets,span,final,{},[],on_day=collect)
    frame=pd.DataFrame(rows);frame.to_csv(out/(stem+'.csv'),index=False,encoding='utf-8-sig')
    cached=[]
    for pi,dayrows in enumerate(b['revision_candidates']):
        for t,items in enumerate(dayrows):
            if not start<=days[t]<=end:continue
            for r in items:cached.append(dict(pair=pi,day=days[t],symbol=symbols[r[0]],tag=b['topics'][r[1]],
                amount_share_rank=int(b['short_theme_rank'][t,r[1]]),unsupported_N3_pass=bool(b['short_theme_rank'][t,r[1]]<=3),
                unsupported_N5_pass=bool(b['short_theme_rank'][t,r[1]]<=5)))
    pd.DataFrame(cached).to_csv(out/f'cached-candidate-filters-{start[:4]}-{end[:4]}.csv',index=False,encoding='utf-8-sig')
    result=dict(scope=f'{start}—{end} dated decision facts; no account or parameter fitting',
        counters=dict(counts),cached_training_setups=len(cached),cached_all_dates_setups=sum(len(r) for p in b['revision_candidates'] for r in p),
        account_runs=0,model_calls=0,universal_N_entry_gate_authority=None,
        authority_finding='N is holding evidence; conditional-order example does not authorize universal N gate for all buys',
        current_maximum_finding='current largest mover is a recognition proxy, not a complete definition of prior leader/strong-stock pullback',
        prior_leader_rows_are_diagnostic_only=True)
    save_json(output,result)
    if out==OUT:save_json(out/'semantic-audit.json',dict(original_run_preserved=True,original_p00_preserved=True,
        status='completed v2 diagnostic has unsupported universal N entry gate; not full #29-5 completion',
        no_return_or_parameter_rerun=True,training_trace=str(output),next='review candidate trace and source-backed remaining buy types'))
    print(json.dumps({k:v for k,v in result.items() if k!='counters'},ensure_ascii=False),flush=True)
    return result


if __name__=='__main__':run()
