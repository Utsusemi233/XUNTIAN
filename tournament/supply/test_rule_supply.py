from datetime import date,timedelta
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import io,json,sqlite3
import unittest
import numpy as np
import pandas as pd

from rule_supply import daily_supply,historical_frequency,supply_band
import replay


class SupplyTests(unittest.TestCase):
    def setUp(self):
        start=date(2024,1,1)
        self.calendar=[(start+timedelta(days=i)).isoformat() for i in range(250)]
        self.day=self.calendar[-1]
        self.asof=self.day+'T20:10:00+08:00'

    def make_rows(self,last):
        values=[x for x in range(1,251) if x!=last]+[last]
        return {day:dict(numerator_complete=True,denominator_complete=True,
                         available_at=day+'T20:00:00+08:00',sell_upper_yuan=value,
                         buyback_lower_yuan=0,increase_lower_yuan=0,free_float_yuan=1000)
                for day,value in zip(self.calendar,values)}

    def test_fixed_bands_at_percentile_boundaries(self):
        for value,expected in [(49,'low'),(50,'middle'),(200,'middle'),(201,'high')]:
            band,pct=supply_band(self.calendar,self.day,self.make_rows(value),self.asof)
            self.assertEqual(band,expected)
            self.assertAlmostEqual(pct,value/250*100)

    def test_unknown_components_and_future_revisions_are_not_zero(self):
        rows=self.make_rows(50)
        first=self.calendar[0]
        rows[first]['sell_upper_yuan']=None
        self.assertEqual(supply_band(self.calendar,self.day,rows,self.asof),(None,'incomplete_supply_or_free_float'))
        rows[first]['sell_upper_yuan']=1
        rows[first]['available_at']=self.day+'T20:11:00+08:00'
        self.assertIsNone(supply_band(self.calendar,self.day,rows,self.asof)[0])
        rows[first]['available_at']=first+'T20:00:00+08:00'
        rows[first]['numerator_complete']=False
        self.assertIsNone(supply_band(self.calendar,self.day,rows,self.asof)[0])

    def test_250_consecutive_sessions_required(self):
        rows=self.make_rows(50)
        del rows[self.calendar[100]]
        self.assertEqual(supply_band(self.calendar,self.day,rows,self.asof),(None,'incomplete_supply_or_free_float'))
        self.assertEqual(supply_band(self.calendar,self.calendar[100],rows,self.asof),(None,'insufficient_250_sessions'))

    def test_same_bucket_only_and_strictly_mature_labels(self):
        rows=[dict(family='state',template='hs300_positive_5d',scope='market',band='low',outcome=1,resolved_at='2025-01-01T20:00:00+08:00'),
              dict(family='state',template='hs300_positive_5d',scope='market',band='low',outcome=0,resolved_at='2025-01-02T20:00:00+08:00'),
              dict(family='state',template='hs300_positive_5d',scope='market',band='high',outcome=0,resolved_at='2025-01-01T20:00:00+08:00')]
        p,n=historical_frequency(rows,'state','hs300_positive_5d','market','low','2025-01-02T20:00:00+08:00')
        self.assertEqual((p,n),(.98,1))
        p,n=historical_frequency(rows,'state','hs300_positive_5d','market','low','2025-01-02T20:01:00+08:00')
        self.assertEqual((p,n),(.5,2))

    def test_complete_observed_zeros_are_valid(self):
        row=dict(numerator_complete=True,denominator_complete=True,available_at=self.asof,
                 sell_upper_yuan=0,buyback_lower_yuan=0,increase_lower_yuan=0,free_float_yuan=100)
        self.assertEqual(daily_supply(row,self.asof),0)
        del row['increase_lower_yuan']
        self.assertIsNone(daily_supply(row,self.asof))

    def test_observed_input_replays_only_strictly_mature_labels(self):
        with TemporaryDirectory() as directory:
            work=Path(directory);tournament=work/'tournament';here=tournament/'supply';here.mkdir(parents=True)
            dates=[(date(2024,1,1)+timedelta(days=i)).isoformat() for i in range(253)]
            (work/'handoff/claude').mkdir(parents=True)
            np.savez_compressed(work/'handoff/claude/daily_ohlc.npz',days=np.array(dates))
            pd.DataFrame({'day':dates,'covered_subtotal_yuan':[100.]*len(dates)}).to_csv(here/'free-float-market-coverage.csv',index=False)
            pd.DataFrame(columns=['usable_session','amount_yuan','category','source','id']).to_csv(here/'observed-plan-inventory.csv.gz',index=False)
            rows=[dict(day=d,available_at=d+'T20:00:00+08:00',numerator_complete=True,denominator_complete=True,
                       sell_upper_yuan=1,buyback_lower_yuan=0,increase_lower_yuan=0,free_float_yuan=100) for d in dates]
            pd.DataFrame(rows).to_csv(here/'market-features-input.csv.gz',index=False)
            pd.DataFrame([{**r,'index_symbol':'SH000986'} for r in rows]).to_csv(here/'index-features-input.csv.gz',index=False)
            pd.DataFrame([{**r,'scope':scope,'variant':'with_est','scope_kind':'observed_plan_index',
                           'observed_net_supply':.01,'supply_band':'high','percentile':100.}
                          for r in rows for scope in ('market','SH000986')]).to_parquet(here/'observed-features.parquet',index=False)
            (tournament/'p1_history').mkdir()
            pd.DataFrame([dict(day=dates[249+i],family='sector',template='index_beats_hs300_20d',subject='SH000986',
                               horizon_days=20,resolve_date=dates[250+i],status='resolved',outcome=1 if i==0 else 0,baseline=.5)
                          for i in range(3)]).to_parquet(tournament/'p1_history/long_replay.parquet',index=False)
            with sqlite3.connect(tournament/'tournament.sqlite') as db:
                db.execute('create table questions(qid,day,created_at,family,template,subject,horizon_days,resolve_date,status,outcome,resolved_at,mode)')
                db.execute('create table forecasts(mode,qid,forecaster_id,prob)')
                for i in range(3):
                    day=dates[249+i];end=dates[250+i];qid=str(i)
                    db.execute('insert into questions values(?,?,?,?,?,?,?,?,?,?,?,?)',
                               (qid,day,day+'T20:10:00+08:00','state','hs300_positive_5d','market',5,end,
                                'resolved',1 if i==0 else 0,end+'T20:10:00+08:00','replay'))
                    db.execute('insert into forecasts values(?,?,?,?)',('replay',qid,'baseline',.5))
            db.close()
            with patch.object(replay,'HERE',here),patch.object(replay,'TOURNAMENT',tournament),redirect_stdout(io.StringIO()):
                replay.main()
            actual=pd.read_csv(here/'state-replay.csv.gz').sort_values('day')
            self.assertTrue(actual.probability.iloc[:2].isna().all())
            self.assertEqual(actual.probability.iloc[2],.98)
            self.assertEqual(actual.history_n.iloc[2],1)
            result=json.loads((here/'replay-result.json').read_text(encoding='utf8'))
            self.assertEqual(result['states'][0]['n'],1)
            sector=pd.read_csv(here/'sector-replay-availability.csv.gz').sort_values('day')
            self.assertTrue(sector.probability.iloc[:2].isna().all())
            self.assertEqual(sector.probability.iloc[2],.98)
            self.assertEqual(result['sector_parquet'][0]['n'],1)

if __name__=='__main__':unittest.main()
