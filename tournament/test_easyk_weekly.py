import importlib.util
import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

spec=importlib.util.spec_from_file_location('easyk_tested',Path(__file__).with_name('easyk_weekly.py'))
easyk=importlib.util.module_from_spec(spec);spec.loader.exec_module(easyk)

HTML='''<meta property="article:published_time" content="2026-11-02T00:00:00+08:00">
<section id="case-1" class="review-case"><p class="review-case-source"><span class="review-case-number">01</span>科技成长事件因子包</p>
<h2 class="review-case-title">【利空】测试事件<span class="review-trigger-suffix">触发后</span></h2>
<span class="review-chart-asset">机器人ETF</span>
<span class="review-chart-trigger-key"><time datetime="2026-10-23">10.23</time></span>
<span class="review-chart-entry-key"><time datetime="2026-10-26">10.26</time></span></section>'''


class EasyKTest(unittest.TestCase):
    def test_parser_and_historical_are_not_forward(self):
        observed=datetime.fromisoformat('2026-11-05T23:35:00+08:00')
        row=easyk.parse_article(HTML,'https://easyk.work/articles/weekly-review-2026-11-01',observed)[0]
        item=easyk.prepare_record(row)
        self.assertEqual((item['event_name'],item['factor_pack'],item['asset']),('测试事件','科技成长事件因子包','机器人ETF'))
        self.assertEqual((item['trigger_date'],item['entry_date']),('2026-10-23','2026-10-26'))
        self.assertEqual((item['source_published_date'],item['source_published_time_precision']),('2026-11-02','date_only'))
        self.assertEqual(item['probability_proxy'],.35)
        self.assertFalse(item['gate_eligible'])
        self.assertEqual(item['mapping']['status'],'fund_name_not_unique')

    def test_unavailable_time_cannot_be_forged(self):
        invalid=HTML.replace('datetime="2026-10-26"','data-missing="true"')
        with self.assertRaises(easyk.SourceError):
            easyk.parse_article(invalid,'https://easyk.work/articles/weekly-review-2026-11-01',datetime.now(easyk.TZ))

    def test_forward_requires_actual_observation_before_entry_deadline(self):
        row=easyk.parse_article(HTML.replace('机器人ETF','科创50').replace('2026-10-26','2026-11-09'),
             'https://easyk.work/articles/weekly-review-2026-11-01',datetime.fromisoformat('2026-11-06T20:10:00+08:00'))[0]
        self.assertTrue(easyk.prepare_record(row)['gate_eligible'])
        row['observed_at']='2026-11-09T09:15:00+08:00'
        self.assertFalse(easyk.prepare_record(row)['gate_eligible'])

    def test_dedup_preserves_sighting_sources(self):
        row=easyk.parse_article(HTML,'https://easyk.work/articles/weekly-review-2026-11-01',datetime.now(easyk.TZ))[0]
        other={**row,'source_url':'https://easyk.work/articles/weekly-review-2026-10-25','source_published_date':'2026-10-26'}
        state={'articles':{'a':{'records':[row]},'b':{'records':[other]}}}
        result=easyk.build_output(state)
        self.assertEqual((result['article_cases'],result['distinct_events']),(2,1))
        self.assertEqual(len(result['records'][0]['source_references']),2)
        self.assertEqual(result['records'][0]['earliest_listed_publication_date'],'2026-10-26')

    def test_weekly_gate_does_not_request_again(self):
        week=datetime.now(easyk.TZ).isocalendar()
        state={'articles':{},'last_weekly_success':f'{week.year}-W{week.week:02d}'}
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'state.json';path.write_text(json.dumps(state),encoding='utf8')
            with patch.object(easyk,'DATA',Path(tmp)),patch.object(easyk,'STATE',path), \
                 patch.object(easyk,'_fetch',side_effect=AssertionError('unexpected request')):
                self.assertEqual(easyk.weekly()['status'],'already_collected_this_week')

if __name__=='__main__':unittest.main()
