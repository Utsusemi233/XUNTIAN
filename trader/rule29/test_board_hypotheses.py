import unittest
import pandas as pd
import numpy as np
from board_hypotheses import sampled_events,forward_returns


def tape(rows):
    return pd.DataFrame([dict(timestamp=pd.Timestamp('2023-12-29T'+clock+':00+08:00'),close=close,low=low,high=11.,
        volume_native=100.,volume_shares=10000.,amount_yuan=close*10000.,input_valid=True) for clock,close,low in rows])


class BoardHypothesesTests(unittest.TestCase):
    def test_same_bar_low_never_invents_reseal(self):
        f=tape([('09:31',11.,10.8),('09:32',11.,10.7)])
        events=sampled_events(f,11.)
        self.assertEqual(sum(e['reseal'] for e in events),0)
        self.assertEqual(sum(e['first_turnover'] for e in events),1)

    def test_each_reseal_uses_its_own_prefix_and_removes_lunch(self):
        first=tape([('11:29',11.,10.9),('11:30',10.8,10.7),('13:01',11.,10.9)])
        before=sampled_events(first,11.)
        after=sampled_events(pd.concat([first,tape([('13:02',10.6,10.5),('13:03',11.,10.8)])]),11.)
        self.assertEqual(before,after[:len(before)])
        self.assertEqual(before[-1]['open_minutes'],1)
        self.assertEqual(after[-1]['open_count'],2)

    def test_cross_training_boundary_is_not_an_exam_label(self):
        close=np.asarray([[10.],[11.]])
        result=forward_returns(close,np.ones_like(close),1,0,11.)
        self.assertTrue(all(np.isnan(v) for v in result.values()))


if __name__=='__main__':unittest.main()
