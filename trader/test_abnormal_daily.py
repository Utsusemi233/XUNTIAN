"""Incremental source updates and the actual daily consumer, without live calls."""
from contextlib import ExitStack,closing
from datetime import datetime
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import pandas as pd
from trader import run,screenplay
from trader.data.sources.abnormal_moves import daily,event_history

DAY='2026-11-06'
AT=datetime.fromisoformat('2026-11-08T21:06:00+08:00')
DAYS=pd.bdate_range(end=DAY,periods=32).strftime('%Y-%m-%d').tolist()


class IncrementalSources(unittest.TestCase):
    def sources(self,stack,*,published=None,indices=None,coverage=None):
        stack.enter_context(patch.object(daily,'calendar_days',return_value=DAYS))
        clock=stack.enter_context(patch.object(daily,'datetime',wraps=datetime));clock.now.return_value=AT
        event=dict(events=[],coverage=coverage or {b:dict(complete=True,covered_days=DAYS[-30:]) for b in ('sse_main','sse_star','szse')})
        stack.enter_context(patch.object(daily,'read_events',return_value=event))
        stack.enter_context(patch.object(daily.adapter,'_benchmarks',return_value=(indices if indices is not None else {(c,d):(100,{}) for c in ('SH000002','SZ399107') for d in DAYS},[])))
        stack.enter_context(patch.object(daily,'_published',return_value=published or {}))
        changed=stack.enter_context(patch.object(daily,'_changed',return_value=False))
        captures=[stack.enter_context(patch.object(daily,name)) for name in ('capture_benchmarks','capture_sse','capture_szse_range')]
        publish=stack.enter_context(patch.object(daily.adapter,'publish_requested',return_value=dict(status='published')))
        return changed,captures,publish

    def test_scope_change_only_publishes_new_or_changed_rows(self):
        with ExitStack() as stack:
            changed,captures,publish=self.sources(stack,published={'SH600207':({},{}),'SH600229':({},{})})
            changed.side_effect=lambda symbol,*args:symbol=='SH600229'
            result=daily.update(['SH600207','SH600229','SZ002578'],DAY)
        publish.assert_called_once_with(['SH600229','SZ002578'],DAY,refresh=True)
        self.assertEqual(result['reused'],['SH600207'])
        self.assertFalse(any(m.called for m in captures))

    def test_next_day_missing_sources_are_incremental_and_failures_stay_visible(self):
        coverage={b:dict(complete=False,covered_days=DAYS[-30:-1]) for b in ('sse_main','sse_star','szse')}
        indices={('SH000002',d):(100,{}) for d in DAYS[:-1]}
        with ExitStack() as stack:
            _,captures,publish=self.sources(stack,indices=indices,coverage=coverage)
            captures[0].side_effect=OSError('unavailable')
            result=daily.update(['SH600207'],DAY)
        captures[0].assert_called_once_with(DAY,DAY,symbols=['SH000002'])
        captures[1].assert_called_once_with('main',DAY,1);captures[2].assert_not_called()
        self.assertEqual(result['capture']['benchmarks:SH000002']['status'],'failed')
        publish.assert_called_once_with(['SH600207'],DAY,refresh=True)

    def test_archive_only_publishes_local_unknown_without_capture(self):
        with ExitStack() as stack:
            _,captures,publish=self.sources(stack,indices={})
            result=daily.update(['SH600207'],DAY,archive_only=True)
        self.assertEqual(result['published'],['SH600207'])
        self.assertFalse(any(m.called for m in captures));publish.assert_called_once()

    def test_event_and_index_changes_only_affect_their_consumer(self):
        packet=dict(formed_at=AT.isoformat(),as_of=AT.isoformat())
        row=dict(official_reset_history_status='complete_published_range',published_events=[])
        events=dict(events=[dict(symbol='SH600229',kind='ordinary_up',publication_day=DAY)],coverage={'sse_main':dict(complete=True)})
        indices={('SH000002',DAY):(100,{})}
        with TemporaryDirectory() as temp,patch.object(daily,'FORWARD',Path(temp)),patch.object(daily.adapter,'HERE',Path(temp)),patch.object(daily,'_old_indices',return_value={DAY:100}):
            self.assertFalse(daily._changed('SH600207',packet,row,[DAY],indices,events,pd.Timestamp(AT)))
            self.assertTrue(daily._changed('SH600229',packet,row,[DAY],indices,events,pd.Timestamp(AT)))
            indices[('SH000002',DAY)]=(101,{})
            self.assertTrue(daily._changed('SH600207',packet,row,[DAY],indices,events,pd.Timestamp(AT)))


class PublishedEvents(unittest.TestCase):
    def test_disjoint_szse_exports_empty_success_and_failed_or_future_sources(self):
        with TemporaryDirectory() as temp,patch.object(event_history,'HERE',Path(temp)):
            root=Path(temp)/'evidence';root.mkdir()
            def export(day,status=None,received='2026-11-06T20:00:00+08:00',records=None):
                tag=root/('szse-public-'+day.replace('-','')+'-'+day.replace('-',''))
                meta=dict(http_status=200,received_at=received,url='source',params=dict(txtStart=day,txtEnd=day))
                if status:meta['status']=status
                Path(str(tag)+'.receipt.json').write_text(json.dumps(meta),'utf8')
                Path(str(tag)+'-page1.json').write_text(json.dumps([dict(metadata=dict(recordcount=len(records or [])))]),'utf8')
                Path(str(tag)+'.rows.json').write_text(json.dumps([[]]+(records or [])),'utf8')
            export('2026-11-05',records=[[dict(cell='A2',value='2026-11-05'),dict(cell='B2',value='002578'),dict(cell='F2',value='异常期间价格涨幅偏离值累计达到20%')]])
            export(DAY,status='received')
            result=event_history.read_events(['2026-11-05',DAY],pd.Timestamp(AT))
            self.assertTrue(result['coverage']['szse']['complete']);self.assertEqual(len(result['events']),1)
            export(DAY,status='failed')
            self.assertFalse(event_history.read_events(['2026-11-05',DAY],pd.Timestamp(AT))['coverage']['szse']['complete'])
            export(DAY,status='received',received='2026-11-09T20:00:00+08:00')
            self.assertFalse(event_history.read_events([DAY],pd.Timestamp(AT))['coverage']['szse']['complete'])


class DailyConsumer(unittest.TestCase):
    def test_scope_and_unknown_projection(self):
        context=dict(account=dict(positions=[dict(symbol='SH600207')],orders=[dict(symbol='SZ002578',status='pending'),dict(symbol='SH600229',status='filled')]))
        with patch.object(screenplay,'observed_theme_groups',return_value=[({},{},[({},dict(symbol='SH601595'))])]):
            self.assertEqual(screenplay.abnormal_symbols(context),['SH600207','SH601595','SZ002578'])
        raw=dict(status='closed_session_fields',missing_symbols=[],rows=[dict(symbol='SH600207',benchmark='SH000002',status='closed_session_diagnostics',event_counts_10d=None,price_distances={},gaps=['missing_publication_history'])])
        with patch('trader.data.sources.abnormal_moves.read_scenario_fields',return_value=raw):
            row=screenplay.abnormal_background(['SH600207'],DAY,AT)['rows'][0]
        self.assertEqual(row[2],dict(status='unknown',gaps=['missing_publication_history']))
        self.assertEqual(row[3],dict(status='unknown'))

    def test_existing_model_states_reuse_original_before_prepare(self):
        with TemporaryDirectory() as temp:
            path=Path(temp)/'books.sqlite'
            with closing(sqlite3.connect(path)) as db,db:
                db.execute(run.decisions.SCHEMA)
            with ExitStack() as stack:
                clock=stack.enter_context(patch.object(run,'datetime',wraps=datetime));clock.now.return_value=AT
                stack.enter_context(patch.object(run,'_calendar',return_value=[DAY]))
                stack.enter_context(patch.object(run,'released',return_value=True))
                stack.enter_context(patch.object(run,'ledger_for',return_value=SimpleNamespace(path=path)))
                prepare=stack.enter_context(patch.object(run,'prepare',side_effect=AssertionError('must not prepare')))
                refresh=stack.enter_context(patch.object(run,'refresh_abnormal_inputs',side_effect=AssertionError('must not refresh')))
                finish=stack.enter_context(patch.object(run,'finish',return_value=dict(status='complete')))
                for state in ('started','failed','complete'):
                    with closing(sqlite3.connect(path)) as db,db:
                        db.execute('DELETE FROM trader_model_calls')
                        db.execute('INSERT INTO trader_model_calls(purpose,day,requested_at,status,input_json,response_json,error) VALUES(?,?,?,?,?,?,?)',('daily-v2',DAY,AT.isoformat(),state,json.dumps(dict(day=DAY,rules=dict(version='original'))),'{"original": true}','prior error'))
                    result=run.main(['daily','--day',DAY,'--revision','v2','--books',str(path)])
                    self.assertEqual(result['status'],state);self.assertTrue(result['reused'])
                prepare.assert_not_called();refresh.assert_not_called()
                self.assertEqual(finish.call_args.args[2],dict(original=True))

    def test_first_daily_enables_refresh_and_stops_if_collection_crosses_window(self):
        with TemporaryDirectory() as temp,ExitStack() as stack:
            path=Path(temp)/'books.sqlite';sqlite3.connect(path).close()
            clock=stack.enter_context(patch.object(run,'datetime',wraps=datetime));clock.now.return_value=AT
            stack.enter_context(patch.object(run,'_calendar',return_value=[DAY]))
            stack.enter_context(patch.object(run,'released',return_value=True))
            stack.enter_context(patch.object(run,'ledger_for',return_value=SimpleNamespace(path=path)))
            stack.enter_context(patch.object(run,'dump'))
            prepare=stack.enter_context(patch.object(run,'prepare',return_value=({},{})))
            stack.enter_context(patch.object(run,'queue_comparators'))
            decide=stack.enter_context(patch.object(run.decisions,'decide',return_value=dict(status='failed')))
            argv=['daily','--day',DAY,'--revision','v2','--books',str(path),'--public-archives-only']
            self.assertEqual(run.main(argv)['status'],'failed')
            self.assertTrue(prepare.call_args.kwargs['source_refresh']);self.assertTrue(prepare.call_args.kwargs['archive_only'])
            decide.reset_mock()
            def late(*a,**k):clock.now.return_value=datetime.fromisoformat('2026-11-09T09:00:00+08:00');return {},{}
            prepare.side_effect=late
            self.assertEqual(run.main(argv)['status'],'missed_decision_window_after_sources')
            decide.assert_not_called()

    def test_prepare_publishes_before_taking_read_cutoff_and_preview_does_not_collect(self):
        with TemporaryDirectory() as temp:
            path=Path(temp)/'books.sqlite';sqlite3.connect(path).close()
            ledger=SimpleNamespace(path=path,snapshot=lambda *a:dict(positions=[],orders=[],open_days=[],close_days=[]),update_permissions=lambda *a:dict(positions=[],orders=[]))
            for refresh,rehearsal in ((True,False),(False,False),(True,True)):
                with ExitStack() as stack:
                    for name,value in [('initialize',None),('settle',None),('quotes_for',({},{})),('execution_permissions',{}),('cash_and_actions',({},[])),('accounting_status',{}),('previous_plan',{}),('dump',None)]:
                        stack.enter_context(patch.object(run,name,return_value=value))
                    stack.enter_context(patch.object(run.inputs,'build',return_value=dict(day=DAY,account=ledger.snapshot(),candidates=[],active_cards=[],information_cutoff='old')))
                    stack.enter_context(patch.object(run.rules,'version',return_value={}))
                    for name,value in [('enabled',True),('reconciliation',{}),('weekly',{}),('build_input',{})]:stack.enter_context(patch.object(screenplay,name,return_value=value))
                    fresh=AT.replace(minute=7);clock=stack.enter_context(patch.object(run,'datetime',wraps=datetime));clock.now.return_value=AT
                    def update(*a):clock.now.return_value=fresh;return dict(status='updated')
                    producer=stack.enter_context(patch.object(run,'refresh_abnormal_inputs',side_effect=update))
                    read=stack.enter_context(patch.object(screenplay,'build_input',return_value={}))
                    context,_=run.prepare(ledger,DAY,AT,Path(temp)/'questions',Path(temp),rehearsal,source_refresh=refresh,archive_only=True)
                    if refresh and not rehearsal:
                        producer.assert_called_once();self.assertEqual(read.call_args.args[1],fresh)
                        self.assertEqual(context['information_cutoff'],fresh.isoformat())
                    else:producer.assert_not_called();self.assertEqual(read.call_args.args[1],AT)


if __name__=='__main__':unittest.main()
