from pathlib import Path
import json
import sys
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parent))
from reference import reference_signals,build_reference


class EnvironmentOnly(unittest.TestCase):
    def row(self):
        return dict(day='2026-11-06',hs300_raw_close=4054.28,hs300_ma120=4603.54175,
            diffusion220=.3909,retreat_streak=1,vix_close=28.18,us10y_change5_bp=-15.,li_alert_high=None)

    def test_three_conditions_are_reference_only(self):
        result=reference_signals(self.row())
        self.assertEqual(result['conditions_met'],3);self.assertEqual(result['execution_effect'],'none')

    def test_missing_external_does_not_become_zero(self):
        row=self.row();row.update(vix_close=24.,us10y_change5_bp=0.)
        result=reference_signals(row)
        self.assertIsNone(result['values']['external']);self.assertEqual(result['conditions_met_range'],[2,3])

    def test_active_output_has_no_allocation_or_forced_action(self):
        provenance=dict(market_source='native',closing_packet_source='packet',free_share_source_last='2026-11-04',
            free_share_axis_last='2026-11-05',free_share_ffill_max_sessions=5)
        source=dict(signal_day='2026-11-06',data_cutoff='2026-11-06T21:40:00+08:00',provenance=provenance)
        result=build_reference(self.row(),source)
        for key in ('configuration','decision','target_weights','stock_weight','orders','risk_overlay'):
            self.assertNotIn(key,result)
        self.assertEqual(result['kind'],'environment_reference')


if __name__=='__main__':unittest.main(verbosity=2)
