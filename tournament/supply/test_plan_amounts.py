import json
from pathlib import Path
import unittest
import tempfile
from unittest.mock import patch
import numpy as np
import pandas as pd

import plan_amounts as p


def document(s):
    return {'pages':[{'page':1,'text':'本公司董事会及全体董事保证公告内容真实、准确和完整，并对其内容的真实性、准确性和完整性承担法律责任。'+s}]}


class AmountTests(unittest.TestCase):
    def test_total_does_not_add_modes(self):
        text = ('重要内容提示：拟通过集中竞价和大宗交易方式合计减持数量不超过27,201,180股。'
                '其中，采取集中竞价方式减持公司股份不超过9,067,060股；'
                '采取大宗交易方式减持公司股份不超过18,134,120股。一、股东情况')
        self.assertEqual(p.extract_document(document(text),'减持')['shares_upper'],27201180)

    def test_equal_caps_for_separate_holders(self):
        text = ('重要内容提示：甲计划通过集中竞价方式减持不超过300,000股。'
                '乙计划通过集中竞价方式减持不超过300,000股。'
                '丙本次拟减持股份297,500股。一、股东基本情况')
        self.assertEqual(p.extract_document(document(text),'减持')['shares_upper'],897500)

    def test_particular_total_and_other_holder(self):
        text = ('重要内容提示：甲拟通过集中竞价和大宗交易合计减持不超过1,000,000股。'
                '乙计划以集中竞价减持股份不超过200,000股。'
                '甲、乙相关情况如下，数量均为本次拟减持数量上限。一、股东基本情况')
        self.assertEqual(p.extract_document(document(text),'减持')['shares_upper'],1200000)

    def test_modes_across_sentences(self):
        text=('重要内容提示：银煌投资计划集中竞价及大宗交易合计减持股份不超过26,430,000股。'
              '其中：通过集中竞价交易方式减持本公司股份数量不超过8,810,000股。'
              '通过大宗交易方式减持本公司股份数量不超过17,620,000股。一、股东情况')
        self.assertEqual(p.extract_document(document(text),'减持')['shares_upper'],26430000)

    def test_reducing_the_held_unrestricted_shares_is_a_plan(self):
        text=('重要内容提示：陈竞宏先生拟通过集中竞价方式或大宗交易方式减持其持有的公司无限售条件流通股'
              '合计不超过21,952,000股，占总股本5%。本次计划自公告之日起15个交易日后开始。一、股东情况')
        self.assertEqual(p.extract_document(document(text),'减持')['shares_upper'],21952000)

    def test_special_notice_is_not_counted_again_in_receipt_narrative(self):
        summary=('李晓华等股东计划通过集中竞价和大宗交易合计减持股份不超过22,000,000股。'
                 '另有员工平台股东计划通过集中竞价和大宗交易合计减持股份不超过2,542,219股。')
        text='特别提示：'+summary+'公司于近日收到股东出具的告知函，'+summary+'一、股东情况'
        self.assertEqual(p.extract_document(document(text),'减持')['shares_upper'],24542219)

    def test_unlabelled_total_with_specific_mode_breakdown(self):
        text=('重要内容提示：股东计划通过集中竞价及大宗交易减持不超过总股本3%的A股，'
              '即不超过80,089,656股A股。具体如下：1、以集中竞价方式减持不超过总股本1%的A股，'
              '即不超过26,696,552股A股，计划减持期间为六个月。2、以大宗交易方式减持不超过总股本2%的A股，'
              '即不超过53,393,104股A股。一、股东情况')
        self.assertEqual(p.extract_document(document(text),'减持')['shares_upper'],80089656)

    def test_explicit_money_order(self):
        raw = ('本次拟以自有资金回购股份，回购资金总金额不超过人民币15,000万元，且不低于10,000万元，'
               '回购价格不超过35元/股。'+'相关拟回购方案。'*6)
        self.assertEqual(p.extract_document(document(raw),'回购')['buyback_lower_yuan'],1e8)

    def test_range_units(self):
        for text in ['拟回购的资金总额为人民币2,920万元至人民币5,840万元。',
                     '拟回购的资金总额为2,920-5,840万元。']:
            self.assertEqual(p.extract_money(p.compact(text),'回购')[0],29200000)

    def test_money_without_the_word_amount(self):
        self.assertEqual(p.extract_money('股东计划增持不低于人民币500万元。','增持')[0],5000000)
        self.assertEqual(p.extract_money('公司拟以不低于人民币500万元回购公司股份。','回购')[0],5000000)

    def test_approximate_sale_proceeds_are_not_a_disclosed_cap(self):
        self.assertTrue(np.isnan(p.extract_money('本次拟减持价格不低于2.8元/股，减持金额约为1,200万元-1,700万元。','减持')[0]))

    def test_actual_spend_and_per_share_prices_not_bounds(self):
        text = '本次拟回购股份，回购价格不超过20元/股。公司累计回购金额不少于500万元，未披露计划资金下限。'
        self.assertTrue(np.isnan(p.extract_money(text,'回购')[0]))

    def test_unknown_remains_missing(self):
        raw = '股东计划自公告发布后通过集中竞价方式减持，具体数量、价格由市场情况决定。'*5
        r = p.extract_document(document(raw),'减持')
        self.assertTrue(np.isnan(r['shares_upper']))
        self.assertTrue(np.isnan(r['sell_upper_yuan_est']))

    def test_repeat_excluded(self):
        raw = '股东计划减持数量不超过1,000,000股。'*12
        r = p.extract_document(document(raw),'减持','股东拟减持股份预披露公告（再次披露）')
        self.assertTrue(np.isnan(r['shares_upper']))
        self.assertEqual(r['extraction_status'],'repeat_disclosure_excluded')

    def test_precise_and_date_only_cutoffs(self):
        cal=['2026-10-16','2026-10-19','2026-10-20','2026-10-21']
        self.assertEqual(p.time_fields('2026-10-19',None,cal)['price_cutoff_day'],'2026-10-16')
        self.assertEqual(p.time_fields('2026-10-19',None,cal)['usable_session'],'2026-10-20')
        self.assertEqual(p.time_fields('2026-10-19','2026-10-19T14:59:59+08:00',cal)['price_cutoff_day'],'2026-10-16')
        self.assertEqual(p.time_fields('2026-10-19','2026-10-19T15:00:00+08:00',cal)['price_cutoff_day'],'2026-10-19')
        self.assertEqual(p.time_fields('2026-10-19','2026-10-19T21:00:00+08:00',cal)['usable_session'],'2026-10-20')
        self.assertEqual(p.time_fields('2026-10-19','2026-10-19T20:10:00.000001+08:00',cal)['usable_session'],'2026-10-20')

    def test_raw_price_and_suspension_are_backward_only(self):
        prices=p.Prices.__new__(p.Prices)
        prices.days=['2026-10-16','2026-10-19','2026-10-20']
        prices.symbols={'SZ000001':0}
        prices.close=np.array([[20.],[np.nan],[90.]])
        prices.factor=np.array([[2.],[2.],[3.]])
        self.assertEqual(prices.before('SZ000001','2026-10-19'),('2026-10-16',10.))

    def test_same_board_plan_duplicate_is_not_a_new_amount(self):
        base=dict(symbol='SZ000001',category='回购',plan_anchor_date='2026-10-15',
            buyback_lower_yuan=1e8,shares_upper=np.nan,sell_upper_yuan=np.nan,
            sell_upper_yuan_est=np.nan,increase_lower_yuan=np.nan,extraction_status='money_explicit_bound')
        frame=pd.DataFrame([{**base,'id':'first','disclosure_at':'2026-10-15T18:00:00+08:00'},
                            {**base,'id':'report','disclosure_at':'2026-11-01T18:00:00+08:00'}])
        result=p.deduplicate_plan_documents(frame)
        self.assertEqual(result.buyback_lower_yuan.count(),1)
        self.assertEqual(result.iloc[1].duplicate_plan_of,'first')

    def test_source_mapping_requires_title_and_no_later_day(self):
        row=dict(id='original',symbol='SZ000001',day='2026-10-19',category='减持',title='关于股东减持股份计划公告')
        def source(ident,day,title):
            return dict(announcementId=ident,secCode='000001',announcementTime=int(p.datetime.fromisoformat(day).replace(tzinfo=p.TZ).timestamp()*1000),announcementTitle=title)
        samples=[source('different','2026-10-19','关于董事减持计划公告'),
                 source('future','2026-10-20',row['title'])]
        with tempfile.TemporaryDirectory() as tmp,patch.object(p,'RAW',Path(tmp)):
            path=Path(tmp)/'cninfo-index-fixture.json'
            path.write_text(json.dumps({'announcements':samples}),encoding='utf8')
            self.assertEqual(p.load_cninfo_mapping([row]),{})
            samples.append(source('prior','2026-10-18',row['title']))
            path.write_text(json.dumps({'announcements':samples}),encoding='utf8')
            self.assertEqual(p.load_cninfo_mapping([row])['original']['announcementId'],'prior')

    def test_wrong_cached_pdf_identity_is_not_used(self):
        with tempfile.TemporaryDirectory() as tmp,patch.object(p,'RAW',Path(tmp)),patch.object(p,'D_TEXT',Path(tmp)),patch.object(p,'CNINFO_MAP',{}):
            path=Path(tmp)/'ANN.json'
            path.write_text(json.dumps({'original_source_id':'wrong','pages':[{'page':1,'text':'cap'}]}),encoding='utf8')
            doc,status,_=p.fetch_document({'id':'ANN','url':'https://example.invalid/original.pdf'},offline=True)
            self.assertIsNone(doc)
            self.assertEqual(status,'cached_original_identity_not_matched')

    def test_renamed_symbol_alias_is_not_counted_as_another_issuer(self):
        with patch.object(p,'CNINFO_MAP',{'ANN':dict(secCode='300114')}):
            doc,status,_=p.fetch_document({'id':'ANN','symbol':'SZ302132','url':'https://example.invalid/original.pdf'},offline=True)
            self.assertIsNone(doc)
            self.assertEqual(status,'source_symbol_not_matched')

    def test_unit_conflict_without_explicit_alternative_stays_missing(self):
        raw=('重要内容提示：股东合计持有公司股份3,222,000股，计划减持合计不超过618,000万股。'
             '计划自公告之日起十五个交易日后的六个月内实施，价格根据市场价格确定。一、股东基本情况。')
        result=p.extract_document(document(raw),'减持')
        self.assertTrue(np.isnan(result['shares_upper']))
        self.assertTrue(np.isnan(result['sell_upper_yuan']))
        self.assertIn('quantity_unit_conflict_unresolved',result['extraction_status'])

    def test_reported_unit_typos_and_independent_mode_paragraphs(self):
        expected={'AN202306081590582539':4759000,'AN202201071539007536':618000,'AN202304171585508616':89022700}
        for ident,shares in expected.items():
            with self.subTest(id=ident):
                doc=json.loads((p.RAW/(ident+'.json')).read_text(encoding='utf8'))
                doc['_local_pdf']=str(p.RAW/(ident+'.pdf'))
                self.assertEqual(p.extract_document(doc,'减持')['shares_upper'],shares)

    def test_seven_original_quantity_transcriptions(self):
        from sell_sample import QUANTITIES
        for ident,(nums,_) in QUANTITIES.items():
            with self.subTest(id=ident):
                doc=json.loads((p.HERE/'sell-original-text'/f'{ident}.json').read_text(encoding='utf8'))
                self.assertEqual(p.extract_document(doc,'减持')['shares_upper'],sum(nums))


if __name__ == '__main__':
    unittest.main()
