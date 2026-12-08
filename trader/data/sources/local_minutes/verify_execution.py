"""Verify the restricted data contract with real candidate/mention consumers."""
from __future__ import annotations

from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path

import pandas as pd

from .catalog import HERE,TZ
from .execution import read_execution_window,candidate_windows,proposal_windows
from .baostock_view import read_baostock_window
from .validate import WORK


def run():
    registry=json.loads((HERE/'qualified-windows.json').read_text('utf8'))
    q=read_execution_window('SH600000','2026-03-31','2026-03-31')
    assert len(q['frame'])==240 and q['frame'].can_match.any()
    assert not q['frame'].loc[q['frame'].volume_native.eq(0),'can_match'].any()
    early=read_execution_window('SH600000','2026-03-31','2026-03-31',as_of='2026-11-06T21:34:46.402761+08:00')
    assert early['status']=='not_available_at_cutoff' and early['frame'].empty
    unqualified=read_execution_window('SZ300750','2020-08-21','2020-08-24')
    assert unqualified['frame'].empty and len(unqualified['missing_sessions'])==2
    placeholder=read_execution_window('SH600000','2026-04-24','2026-04-24',family='csv_native')
    assert placeholder['frame'].empty
    intraminute=read_execution_window('SH600000','2026-03-31T09:31:00+08:00','2026-03-31T09:35:00+08:00',decision_at='2026-03-31T09:31:30+08:00')
    assert not intraminute['frame'].loc[intraminute['frame'].timestamp.dt.strftime('%H:%M').isin(['09:31','09:32']),'can_match'].any()

    # An actual J/group message, its original message clock and requested stock.
    mentions_path=WORK/'handoff/claude/j_minutes_mentions.csv'
    mentions=pd.read_csv(mentions_path)
    mentions=mentions.loc[mentions.code.eq('SH600176')&mentions.date_local.eq('2026-08-03')]
    requests=[dict(request_id=m.message_id,symbol=m.code,start=m.time_local,end=m.date_local,
        family='gm',decision_at=m.time_local,evidence=dict(source_file=str(mentions_path),message_id=m.message_id))
        for m in mentions.itertuples(index=False)]
    j=candidate_windows(requests)
    assert len(j['packets'])==2 and all(len(p['frame'])==120 for p in j['packets'])
    assert all(p['frame'].can_match.any() for p in j['packets'])
    b=read_baostock_window('SH600176','2026-08-03','2026-08-03',decision_at=requests[0]['decision_at'])
    assert len(b['frame'])==48 and int(b['frame'].can_match.sum())==24

    # Today's actual candidates are requested for their real next session.
    proposals_path=WORK/'trader/rule29/output/proposals.json'
    p=proposal_windows(proposals_path,'2026-11-09',family='baostock_5m')
    assert p['signal_day']=='2026-11-06' and all(c['rows']==0 for c in p['coverage'])
    try:proposal_windows(proposals_path,'2026-03-31')
    except ValueError:pass
    else:raise AssertionError('Today candidates were allowed to become historical signals')

    # All registered snapshots are consumed once to publish actual usable rows.
    coverage=[]
    for cert in registry['windows']:
        packet=read_execution_window(cert['symbol'],cert['day'],cert['day'],cert['family'])
        assert len(packet['coverage'])==1
        coverage.append(dict(symbol=cert['symbol'],family=cert['family'],**packet['coverage'][0]))
    pd.DataFrame(coverage).drop(columns=['evidence','exclusion_counts']).to_csv(HERE/'available-windows.csv',index=False,encoding='utf-8-sig')
    result=dict(verified_at=datetime.now(TZ).isoformat(),qualified_windows=len(coverage),
        native_rows=sum(c['rows'] for c in coverage),matchable_rows=sum(c['matchable_rows'] for c in coverage),
        distinct_stock_days=len({(c['symbol'],c['day']) for c in coverage}),
        j_actual_mentions=j['coverage'],j_message_trade_signal_asserted=False,
        actual_scoring_proposals={k:v for k,v in p.items() if k!='packets'},
        checks=['source receipt cutoff','old adjusted windows excluded','4/24 placeholder excluded',
            'zero-volume rows excluded without blocking entire valid day','intraminute decision excludes predecision path',
            'actual J mention consumed after its own timestamp','native BaoStock 5m remains 5m',
            'actual dated Sol proposals consumed for Nov9 only; no future price invented'],
        strategy_or_accounts_modified=False)
    (HERE/'execution-verification.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf8')
    print(json.dumps({k:v for k,v in result.items() if k not in ('actual_scoring_proposals','j_actual_mentions')},ensure_ascii=False))
    return result


if __name__=='__main__':run()
