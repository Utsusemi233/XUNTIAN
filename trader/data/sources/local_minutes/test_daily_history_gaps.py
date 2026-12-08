"""Gap data must preserve no-trade identity and existing price/cache consumers."""
import unittest
from unittest.mock import Mock

from .daily_history import DailyHistory


class ExplicitDailyGaps(unittest.TestCase):
    def setUp(self):
        self.history=DailyHistory.__new__(DailyHistory)
        self.history.version='base-price-version'
        self.history.gap_rows={}
        self.history._base_bar=Mock(return_value=dict(status='local_daily_gap',source=None))

    def row(self,symbol,day,status='available',**extra):
        value=dict(symbol=symbol,day=day,kind='etf',status=status,open='0.735',high='0.737',
                   low='0.719',close='0.724',source_file='raw.json',receipt_path='receipt.json',
                   available_at='2026-11-07T07:44:00+08:00',upstream_received_at='2026-11-07T07:43:00+08:00',
                   source_name='raw_daily',price_basis='unadjusted_yuan')
        value.update(extra)
        self.history.gap_rows[(symbol,day)]=value
        return value

    def test_per_key_version_leaves_unrelated_cache_unchanged(self):
        self.row('SZ159516','2026-09-21')
        self.assertEqual(self.history.key_version([('SH600000','2026-09-21')]),self.history.version)
        self.assertNotEqual(self.history.key_version([('SZ159516','2026-09-21')]),self.history.version)

    def test_explicit_no_trade_rows_do_not_leak_carried_or_offering_prices(self):
        for status,extra in [('suspended_no_trade',dict(kind='stock',reason='tradestatus=0')),
                             ('pre_listing_no_trading',dict(kind='stock',listing_date='2026-10-13'))]:
            with self.subTest(status=status):
                symbol='SH600825' if status=='suspended_no_trade' else 'SZ301660'
                self.row(symbol,'2026-09-21',status,**extra)
                bar=self.history.bar(symbol,'2026-09-21')
                self.assertEqual(bar['status'],status)
                for field in ('open','high','low','close','volume_native','closed_at_limit_up','touched_limit_up'):
                    self.assertIsNone(bar[field])
        self.history._base_bar.assert_not_called()

    def test_raw_etf_precision_and_existing_available_source_are_preserved(self):
        self.row('SZ159516','2026-09-21')
        bar=self.history.bar('SZ159516','2026-09-21')
        self.assertEqual([bar[k] for k in ('open','high','low','close')],[0.735,0.737,0.719,0.724])
        self.assertIsNone(bar['closed_at_limit_up'])
        existing=dict(status='available',source=dict(path='existing'))
        self.history._base_bar.return_value=existing
        self.row('SZ159516','2026-09-22')
        self.assertIs(self.history.bar('SZ159516','2026-09-22'),existing)


if __name__=='__main__':unittest.main()
