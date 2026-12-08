from copy import deepcopy
import unittest
import numpy as np
import pandas as pd
from model_exam_input import HistoricalInput
from test_model_exam import bundle


def maker(b):
    obj=HistoricalInput.__new__(HistoricalInput);obj.b=b;obj.names={a:j for j,a in enumerate(b['symbols'])};obj.topics={'fixture':0}
    obj.packets={d:dict(rows={a[2:]:dict(tags=['fixture']) for a in b['symbols']}) for d in b['days']}
    obj.latest={};obj.seen=-1;obj.aliases={};obj.topic_aliases={};obj.selected=lambda d:0
    obj.feedback=pd.DataFrame(dict(day=b['days'],first_board_count=1.)).set_index('day')
    obj.index=pd.DataFrame(dict(day=b['days'],close=100.)).set_index('day')
    return obj


class InputTests(unittest.TestCase):
    def test_future_price_and_topic_changes_cannot_change_the_prior_evening(self):
        b=bundle();s=b['days'].index('2024-01-02');changed=deepcopy(b)
        for value in changed['data'].values():value[s+1:]=8888.
        changed['revision_state'][:,s+1:]=4;changed['short_theme_leader'][s+1:]=5
        a=maker(b);c=maker(changed)
        c.packets['2024-01-03']=dict(rows={'600001':dict(tags=['future-only'])})
        state=dict(cash=1e7,lots=[],marks={},claims={})
        left,_=a.build(s,state,'2024-01-03',{});right,_=c.build(s,state,'2024-01-03',{})
        self.assertEqual(left,right)
        self.assertIsNone(left['今日事实']['day'])
        self.assertTrue(all(r['symbol'].startswith('ASSET_') for r in left['前三题材']['front']))


if __name__=='__main__':unittest.main()
