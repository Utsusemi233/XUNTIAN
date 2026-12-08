from pathlib import Path
import sys
import unittest
import numpy as np
import pandas as pd

sys.path.insert(0,str(Path(__file__).resolve().parent))
from features import build


class ObservedFeatures(unittest.TestCase):
    def setUp(self):
        self.days=pd.bdate_range('2024-01-01',periods=253).strftime('%Y-%m-%d').tolist()
        self.denominator=pd.DataFrame([dict(day=d,scope=s,observed_free_float_yuan=1000.,price_observed=10,free_covered=9)
            for d in self.days for s in ('market','SH000986')])

    def test_estimates_are_separate_and_unknown_plan_day_stays_unknown(self):
        plans=pd.DataFrame([
            dict(id='a',symbol='SH600001',category='减持',usable_session=self.days[249],sell_upper_yuan=10.),
            dict(id='b',symbol='SH600002',category='减持',usable_session=self.days[249],sell_upper_yuan_est=50.),
            dict(id='c',symbol='SH600003',category='减持',usable_session=self.days[249]),
            dict(id='d',symbol='SH600001',category='回购',usable_session=self.days[249],buyback_lower_yuan=5.),
            dict(id='e',symbol='SH600001',category='增持',usable_session=self.days[250]),
        ])
        frame=build(plans,self.denominator,self.days,lambda d,s:'SH000986',coverage_end=self.days[251])
        market=frame[frame.scope.eq('market')].set_index(['day','variant'])
        disclosed=market.loc[(self.days[249],'disclosed')]
        estimated=market.loc[(self.days[249],'with_est')]
        self.assertAlmostEqual(disclosed.observed_net_supply,.005)
        self.assertAlmostEqual(estimated.observed_net_supply,.055)
        self.assertEqual(estimated.missing_amount_count,1)
        self.assertEqual(estimated.estimated_count,1)
        self.assertEqual(estimated.sell_upper_yuan,10.)
        self.assertEqual(estimated.sell_upper_yuan_est,50.)
        self.assertTrue(np.isnan(market.loc[(self.days[250],'with_est')].observed_net_supply))
        self.assertIsNone(market.loc[(self.days[250],'with_est')].supply_band)
        # No indexed plan differs from an unknown amount and from an unobserved date.
        self.assertEqual(market.loc[(self.days[251],'with_est')].observed_net_supply,0.)
        self.assertTrue(np.isnan(market.loc[(self.days[252],'with_est')].observed_net_supply))

    def test_missing_past_observation_is_not_filled_and_future_cannot_change_rank(self):
        plans=pd.DataFrame([dict(id=str(i),symbol='SH600001',category='减持',usable_session=d,sell_upper_yuan=float(i+1))
                            for i,d in enumerate(self.days)])
        plans.loc[100,'sell_upper_yuan']=np.nan
        frame=build(plans,self.denominator,self.days,lambda d,s:'SH000986',coverage_end=self.days[-1])
        g=frame[frame.scope.eq('market') & frame.variant.eq('with_est')].set_index('day')
        self.assertIsNone(g.loc[self.days[248],'supply_band'])
        self.assertEqual(g.loc[self.days[249],'window_valid_days'],249)
        self.assertEqual(g.loc[self.days[249],'supply_band'],'high')
        plans.loc[250:,'sell_upper_yuan']=1e15
        changed=build(plans,self.denominator,self.days,lambda d,s:'SH000986',coverage_end=self.days[-1])
        row=changed[(changed.scope=='market') & (changed.variant=='with_est') & (changed.day==self.days[249])].iloc[0]
        self.assertEqual(row.percentile,g.loc[self.days[249],'percentile'])


if __name__=='__main__':unittest.main()
