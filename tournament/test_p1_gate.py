import json
import unittest

from p1_gate import assess,render
from scoreboard import score
import test_scoreboard as fixture


class P1Tests(unittest.TestCase):
    setUp=fixture.ScoreboardTests.setUp
    tearDown=fixture.ScoreboardTests.tearDown
    add=fixture.ScoreboardTests.add

    def test_llm_human_pool_templates_not_families_forecasters_or_modes(self):
        for i in (60,61):
            for _ in range(50):
                self.add(index=i,mode="forward",family="stock",template="a",forecaster="llm-one",p=.98)
                self.add(index=i,mode="forward",family="stock",template="b",forecaster="llm-one",p=.98)
        self.add(index=61,mode="forward",family="state",forecaster="llm-one",p=.02)
        self.add(index=61,mode="forward",family="stock",forecaster="human-one",p=.02)
        self.add(index=61,mode="replay",family="stock",forecaster="llm-one",p=.02)
        report=score(self.db,"forward",self.calendar[65],self.calendar)
        pooled={(r['family'],r['forecaster_id']):r for r in report['family_rows']}
        self.assertEqual(pooled['stock','llm-one']['n'],200)
        self.assertAlmostEqual(pooled['stock','llm-one']['skill'],.9984)
        self.assertEqual(pooled['state','llm-one']['n'],1)
        self.assertEqual(pooled['stock','human-one']['n'],1)
        a=assess(self.db,self.calendar[65],self.calendar)
        self.assertTrue(next(r for r in a['models_and_humans'] if r['family']=='stock' and r['forecaster_id']=='llm-one')['qualified'])
        self.assertFalse(a['passed'])  # Before November 30, never announce P1 passed.
        self.assertIn('family内全部模板',render(a))

    def test_pool_sums_paired_losses_instead_of_averaging_template_skills(self):
        self.add(index=60,mode='forward',forecaster='llm-test',template='large-base',p=.8,baseline=.2)
        self.add(index=61,mode='forward',forecaster='llm-test',template='small-base',p=.8,baseline=.9)
        r=score(self.db,'forward',self.calendar[65],self.calendar)['family_rows'][0]
        self.assertAlmostEqual(r['skill'],1-.08/.65)

    def test_program_replay_window_stays_fixed_and_forward_flip_is_separate(self):
        for i in (30,31):
            for _ in range(100):
                self.add(index=i,mode='replay',forecaster='rule-test',p=.98)
        self.add(index=100,mode='forward',forecaster='rule-test',p=.02)
        self.add(index=101,mode='forward',forecaster='rule-test',p=.02)
        a=assess(self.db,'2026-11-30',self.calendar)
        r=a['programs'][0]
        self.assertEqual(r['n'],200)
        self.assertEqual(a['replay_as_of'],self.calendar[32])
        self.assertEqual(r['status'],'direction_reversed')
        self.assertGreater(r['skill'],0)
        self.assertLess(r['forward_skill'],0)
        self.assertFalse(a['passed'])

    def test_program_waits_for_direction_then_can_qualify(self):
        for i in (95,96):
            for _ in range(100):
                self.add(index=i,mode='replay',forecaster='ml-test',p=.98)
        a=assess(self.db,'2026-11-30',self.calendar)
        self.assertEqual(a['programs'][0]['status'],'forward_unconfirmed')
        for i in (100,101):
            self.add(index=i,mode='forward',forecaster='ml-test',p=.8)
        a=assess(self.db,'2026-11-30',self.calendar)
        self.assertTrue(a['passed'])

    def test_state_models_defer_only_when_insufficient_and_expire_dec31(self):
        for i in (95,96):
            self.add(index=i,mode='forward',family='state',forecaster='llm-state',p=.98)
        a=assess(self.db,'2026-11-30',self.calendar)
        self.assertEqual(a['models_and_humans'][0]['status'],'deferred')
        self.assertEqual(a['models_and_humans'][0]['reassess_on'],'2026-12-31')
        self.assertFalse(a['passed'])
        end=assess(self.db,'2026-12-31',self.calendar)
        self.assertEqual(end['models_and_humans'][0]['status'],'insufficient_samples')
        self.assertEqual(end['deferred_state_groups'],0)

    def test_actual_asof_and_readonly_no_backfilled_forecast_validation(self):
        self.add(index=100,mode='forward',forecaster='llm-changed',made=self.calendar[102]+'T20:10:00+08:00')
        before=self.db.total_changes
        a=assess(self.db,'2026-11-30',self.calendar)
        self.assertEqual(a['models_and_humans'][0]['n'],0)
        self.assertEqual(self.db.total_changes,before)
        self.assertIn('下一周新题',a['revision_policy'])
        json.dumps(a,allow_nan=False)

    def test_forward_only_program_is_reported_without_invented_replay(self):
        self.add(index=100,mode='forward',forecaster='rule-new',p=.98)
        a=assess(self.db,'2026-11-30',self.calendar)
        self.assertEqual(a['programs'][0]['n'],0)
        self.assertEqual(a['programs'][0]['forward_n'],1)
        self.assertEqual(a['programs'][0]['status'],'insufficient_replay_samples')

    def test_state_with_enough_bad_samples_is_not_deferred(self):
        for i in (95,96):
            for _ in range(100):self.add(index=i,mode='forward',family='state',forecaster='llm-state',p=.02)
        a=assess(self.db,'2026-11-30',self.calendar)
        self.assertEqual(a['models_and_humans'][0]['n'],200)
        self.assertEqual(a['models_and_humans'][0]['status'],'not_stable')


if __name__=='__main__':unittest.main()
