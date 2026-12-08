import json
from pathlib import Path
import tempfile
import unittest

from .adapter import _issuer_classifications


class IssuerIdentityTests(unittest.TestCase):
    def test_hsi_subindices_and_total_returns_do_not_replace_named_price_index(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            rows = [
                dict(indexName='恒生指数', indexType='PI', categoryName='市值指数', indexCode='00001.00', indexSeriesCode='hsi'),
                dict(indexName='恒生金融分类指数', indexType='PI', categoryName='行业指数', indexCode='00002.00', indexSeriesCode='hsi'),
                dict(indexName='恒生指数', indexType='TRI', categoryName='市值指数', indexCode='00001.10', indexSeriesCode='hsi'),
            ]
            self.write_sources(folder, rows)
            info = {'HSI.HI': dict(indx_name='恒生指数', pub_party_name='恒生指数有限公司', pub_date='19691124')}
            result, _ = _issuer_classifications(folder, info, {})
            self.assertEqual(result['HSI.HI']['issuer_index_code'], '00001.00')
            self.assertEqual(result['HSI.HI']['category'], '市值指数')
            info['HSI.HI']['indx_name'] = '没有对应原件的指数'
            result, _ = _issuer_classifications(folder, info, {})
            self.assertEqual(result, {})

    def test_duplicate_full_name_is_not_arbitrarily_selected(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            row = dict(indexName='恒生指数', indexType='PI', categoryName='市值指数', indexCode='00001.00', indexSeriesCode='hsi')
            self.write_sources(folder, [row, dict(row, indexCode='OTHER')])
            info = {'HSI.HI': dict(indx_name='恒生指数', pub_party_name='恒生指数有限公司', pub_date='19691124')}
            result, _ = _issuer_classifications(folder, info, {})
            self.assertEqual(result, {})

    def test_cni_requires_code_name_and_sector_category(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            cni = [dict(indexcode='399395', indexname='国证有色', indexfullcname='国证有色金属行业指数', indextype='201')]
            self.write_sources(folder, [], cni)
            indices = {'399395.SZ': [dict(name='国证有色', list_date='20121029')],
                       '399395.SH': [dict(name='另一指数', list_date='20121029')]}
            result, _ = _issuer_classifications(folder, {}, indices)
            self.assertEqual(set(result), {'399395.SZ'})
            self.assertEqual(result['399395.SZ']['category'], '行业指数')

    @staticmethod
    def write_sources(folder, hsi, cni=None):
        for label, payload in [('hsi-indexes', {'code':'0', 'data':hsi}),
                               ('cni-industry-page1', {'code':200, 'data':{'rows':cni or []}})]:
            (folder/(label+'.json')).write_text(json.dumps(payload, ensure_ascii=False), encoding='utf8')
            (folder/(label+'.meta.json')).write_text(json.dumps({
                'status':200, 'url':'https://example.test/source', 'observed_at':'2026-11-06T23:44:59+08:00'}), encoding='utf8')


if __name__ == '__main__':
    unittest.main()
