import importlib.util
import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

spec=importlib.util.spec_from_file_location('p1_human_labels_tested',Path(__file__).with_name('p1_human_labels.py'))
m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)


class LabelsTest(unittest.TestCase):
    def setUp(self):
        self.day='2026-11-10';self.deadline=m.instant('2026-11-11T09:15:00+08:00')
        self.created='2026-11-10T20:10:00+08:00'
        self.snapshot=m.instant('2026-11-10T20:11:00+08:00');self.read=m.instant('2026-11-10T20:12:00+08:00')
        self.item={'source_ids':['group:message'],'quote_type':'native_text','tone':'明确','horizon':'明天',
                   'target':'示例股份','claim':'明天收盘涨停'}
        self.label={'date':self.day,'next_day_market_in_input':False,'可检验预判':[self.item,self.item.copy()]}
        self.chat={'group:message':{'sender_uid':m.J_UID,'text':'示例股份明天收盘涨停','forwarded':False,'recalled':False,'system':False}}
        self.raw=[{'gid':'group','id':'message','sender':m.J_UID,'text':'示例股份明天收盘涨停',
                   'at':m.instant('2026-11-10T14:00:00+08:00'),'seen':m.instant('2026-11-10T14:01:00+08:00')}]
        self.q=[{'qid':'same','family':'stock','subject':'SZ000001','created_at':self.created,
                 'rule':{'signal_day':self.day,'metric':'promote','horizon':1}}]

    def run_case(self):
        class Clock(datetime):
            @classmethod
            def now(cls,tz=None):return datetime(2026,11,10,20,13,tzinfo=m.TZ)
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/(self.day+'.json');path.write_text('{}',encoding='utf8')
            with patch.object(m,'LABELS',Path(tmp)),patch.object(m,'datetime',Clock),patch.object(m,'read_snapshot',return_value=(self.label,self.snapshot,self.read)), \
                 patch.object(m,'_chat_rows',return_value=self.chat):
                return m.label_forecasts(self.day,self.q,{'示例股份':'SZ000001'},self.raw,self.deadline)

    def test_late_label_never_backdated_and_deduplicated(self):
        output,stats=self.run_case()
        self.assertEqual(output,[]);self.assertEqual(stats['late_label_input_unproven'],2)
        self.label.update(input_cutoff='2026-11-10T20:09:00+08:00',input_snapshot_at='2026-11-10T20:09:30+08:00')
        output,stats=self.run_case()
        self.assertEqual(len(output),1);self.assertEqual(stats['duplicate_rows'],1)
        self.assertEqual(output[0]['made_at'],'2026-11-10T20:13:00+08:00')
        self.assertEqual(output[0]['source_original_at'],'2026-11-10T14:00:00+08:00')

    def test_post_question_message_and_other_author_are_excluded(self):
        self.label.update(input_cutoff='2026-11-10T20:09:00+08:00',input_snapshot_at='2026-11-10T20:09:30+08:00')
        self.raw[0]['seen']=m.instant('2026-11-10T20:11:00+08:00')
        self.assertEqual(self.run_case()[0],[])
        self.raw[0]['seen']=m.instant('2026-11-10T14:01:00+08:00');self.chat['group:message']['sender_uid']='other'
        self.assertEqual(self.run_case()[0],[])

    def test_exact_definition_and_horizon_required(self):
        self.snapshot=m.instant('2026-11-10T20:00:00+08:00')
        for row in self.label['可检验预判']:row['claim']='明天一字板'
        self.assertEqual(self.run_case()[0],[])
        for row in self.label['可检验预判']:row.update(claim='明天收盘涨停',horizon='明天或后天')
        self.assertEqual(self.run_case()[0],[])


if __name__=='__main__':unittest.main()
