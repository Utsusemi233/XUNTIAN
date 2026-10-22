"""STAR boundaries only. All orders/receipts/clocks use isolated temp accounts.

The artificial 688111 identity below is not a real quote or a principal order.
"""
import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlencode

import test_forward as fixtures
import test_contract_v2 as v2
from paperlab.forward import ReceiptReader, acceptance_in_cage, MatchingContext
from paperlab.market_rules import normal_limit_rule, RULE_POLICY
from paperlab.native import NativeBook
from paperlab.replay import FeeModel
from paperlab.storage import digest

S = "688111.XSHG"
DAY = fixtures.DAY
CALENDAR = ["2026-10-21", DAY, "2026-10-23"]


class StarBoundaryTests(unittest.TestCase):
    write = fixtures.ForwardWiringTests.write
    observe = fixtures.ForwardWiringTests.observe

    def setup_account(self, root, quantity=200, limit=10.1):
        with patch.object(fixtures, "S", S):
            return fixtures.ForwardWiringTests.setup_account(self, root, quantity, limit)

    def sources(self, root):
        entry = fixtures.ForwardWiringTests.sources(self, root)
        entry["symbol"] = S
        def rewrite(ref):
            record = json.loads(Path(ref["path"]).read_text())
            record = json.loads(json.dumps(record).replace("600029.SH", "688111.SH"))
            for row in record.get("response", {}).get("data", {}).get("list", []):
                if "high_limit" in row:
                    row.update(high_limit=12., low_limit=8.)
            return self.write(root, "star_"+Path(ref["path"]).name, record)
        for key in ("minuteReceipt", "metadataReceipt", "calendarReceipt", "currentSnapshotReceipt"):
            entry[key] = rewrite(entry[key])
        entry["acceptanceByOrder"] = {"o1": rewrite(entry["acceptanceByOrder"]["o1"])}
        entry["actionsBySymbol"] = {}  # No carry inventory in these fresh accounts.
        return entry

    def raw_mode0_and_composites(self, root, entry):
        record = json.loads(Path(entry["minuteReceipt"]["path"]).read_text())
        record["response"]["data"].pop("candle_mode")
        query = {"freq":"1min", "count":"10", "start_time":"20261022", "end_time":"20261022", "candle_mode":"0"}
        endpoint = "https://api.zizizaizai.com/v3/market/kline/minute/688111.SH"
        record.update(url=endpoint+"?"+urlencode(query), request=dict(method="GET", endpoint=endpoint, query=query))
        raw = Path(root)/"star_minute.bin"
        raw.write_bytes(json.dumps(record["response"], separators=(",", ":")).encode())
        record.update(rawEntitySha256=digest(raw.read_bytes()), rawResponseFile=dict(path=str(raw), sha256=digest(raw.read_bytes())))
        entry["minuteReceipt"] = self.write(root, "star_bound_minute.json", record)
        for acceptance in (False, True):
            name = "pre" if acceptance else "current"
            at = "09:58:59" if acceptance else "10:02:01"
            ref = v2.SourceContractV2Tests.book(self, root, "main_"+name, at=at)
            book = json.loads(Path(ref["path"]).read_text())
            entity = Path(book["rawResponseFile"]["path"]).read_bytes().replace(b"sh600029", b"sh688111")
            entity_path = Path(root)/("star_"+name+".bin"); entity_path.write_bytes(entity)
            book.update(url="https://hq.sinajs.cn/list=sh688111", rawEntitySha256=digest(entity),
                        rawResponseFile=dict(path=str(entity_path), sha256=digest(entity)))
            band_ref = entry["acceptanceByOrder"]["o1"] if acceptance else entry["currentSnapshotReceipt"]
            bands = json.loads(Path(band_ref["path"]).read_text())
            for key in ("source_time", "is_paused", "is_st"):
                bands["response"]["data"]["list"][0].pop(key)
            composite = dict(book=self.write(root, "star_"+name+"_book.json", book),
                             bands=self.write(root, "star_"+name+"_bands.json", bands))
            if acceptance: entry["acceptanceByOrder"]["o1"] = composite
            else: entry["currentSnapshotReceipt"] = composite

    def test_stage_quantity_200_201_100000_and_maximum(self):
        for qty in (200, 201, 100000):
            with self.subTest(qty=qty), tempfile.TemporaryDirectory() as root:
                store, _, _ = self.setup_account(root, qty)
                staged = store.restore()[1]["orders"][0]
                self.assertEqual(staged["quantity"], qty)
                self.assertEqual(staged["rulePolicyVersion"], RULE_POLICY)
        for qty in (1, 199, 100001):
            with self.subTest(qty=qty), tempfile.TemporaryDirectory() as root:
                with self.assertRaisesRegex(ValueError, "QUANTITY_INVALID_STAR"):
                    self.setup_account(root, qty)

    def test_20_percent_band_and_tick_minimum_preserve_mainboard_10(self):
        star, main = normal_limit_rule(S), normal_limit_rule("600029.XSHG")
        self.assertEqual(star.bands(10), (12., 8.))
        self.assertEqual(main.bands(10), (11., 9.))
        self.assertEqual(star.bands(.01), (.02, .01))
        with tempfile.TemporaryDirectory() as root:
            entry = self.sources(root)
            reader = ReceiptReader(datetime.fromisoformat(DAY+"T10:02:03+08:00"))
            self.assertEqual(reader.quote(entry["currentSnapshotReceipt"], S, reader.wall)[0]["high_limit"], 12.)
            rec = json.loads(Path(entry["currentSnapshotReceipt"]["path"]).read_text())
            rec["response"]["data"]["list"][0].update(high_limit=11., low_limit=9.)
            with self.assertRaisesRegex(ValueError, "NONSTANDARD_OR_EXRIGHTS_REFERENCE_BAND"):
                reader.quote(self.write(root,"wrong10.json",rec), S, reader.wall)

    def test_star_two_percent_cage_has_no_mainboard_ten_tick_exception(self):
        row = dict(ask_price1=2., bid_price1=2.)
        for symbol, side, price, allowed in [(S,"BUY",2.04,True),(S,"BUY",2.05,False),
                (S,"SELL",1.96,True),(S,"SELL",1.95,False),
                ("600029.XSHG","BUY",2.10,True),("600029.XSHG","SELL",1.90,True)]:
            self.assertEqual(acceptance_in_cage(dict(symbol=symbol, side=side, limitPrice=price),row), allowed)
        low = dict(ask_price1=.10,bid_price1=.10)
        self.assertTrue(acceptance_in_cage(dict(symbol=S,side="BUY",limitPrice=.11),low))
        self.assertFalse(acceptance_in_cage(dict(symbol=S,side="BUY",limitPrice=.12),low))
        self.assertTrue(acceptance_in_cage(dict(symbol=S,side="SELL",limitPrice=.09),low))
        with self.assertRaisesRegex(ValueError,"WITHOUT_DISPLAYED_BOOK_UNSUPPORTED"):
            acceptance_in_cage(dict(symbol=S,side="BUY",limitPrice=10),dict(ask_price1=0,bid_price1=0))

    def test_sell_entire_residual_and_t_plus_one_with_unchanged_fees(self):
        book = NativeBook(DAY, CALENDAR)
        at = datetime.fromisoformat(DAY+"T10:00:00+08:00")
        fee = FeeModel()
        book.roll_day(at, True)
        book.apply("b", "buy", S, "BUY", 201, 10., fee.calculate(DAY,"BUY",10.,201), at)
        rule = dict(minimumQuantity=200,quantityIncrement=1)
        context = MatchingContext(book,{},CALENDAR,S,DAY,rule)
        self.assertTrue(context._valid_quantity(rule,"SELL",201,S))
        self.assertFalse(context._valid_quantity(rule,"SELL",199,S))
        self.assertEqual(book.position(S).closable, 0)
        tomorrow = datetime.fromisoformat("2026-10-23T10:00:00+08:00")
        with self.assertRaisesRegex(ValueError,"CORPORATE_ACTIONS_UNKNOWN"):
            book.roll_day(tomorrow,False)
        book.roll_day(tomorrow, True)  # Isolated explicit no-action fixture only.
        self.assertEqual(book.position(S).closable, 201)
        book.apply("s", "sell", S, "SELL", 200, 10., fee.calculate("2026-10-23","SELL",10.,200), tomorrow)
        self.assertTrue(context._valid_quantity(rule,"SELL",1,S))
        self.assertTrue(normal_limit_rule(S).valid_quantity("SELL",1,1))
        self.assertFalse(normal_limit_rule(S).valid_quantity("SELL",1,199))
        book.apply("s2", "sell2", S, "SELL", 1, 10., fee.calculate("2026-10-23","SELL",10.,1), tomorrow)
        self.assertEqual(book.position(S).quantity,0)
        self.assertEqual(fee.calculate(DAY,"BUY",10.,201),dict(commission=5.,stamp_tax=0.,transfer_fee=.02))
        self.assertEqual(fee.calculate(DAY,"SELL",10.,200),dict(commission=5.,stamp_tax=1.,transfer_fee=.02))
        self.assertEqual(book.summary()["cash"], 9_999_983.95)

    def test_raw_composite_201_fill_persists_native_t_plus_one(self):
        with tempfile.TemporaryDirectory() as root:
            store, _, _ = self.setup_account(root, 201)
            entry = self.sources(root); self.raw_mode0_and_composites(root, entry)
            result = self.observe(store,dict(id="star_201",bars=[entry]))
            self.assertEqual(len(result["newTrades"]),1, result)
            trade = result["newTrades"][0]
            self.assertEqual((trade["quantity"],trade["executionPrice"]),(201,10.01))
            self.assertEqual(trade["rulePolicyVersion"],RULE_POLICY)
            self.assertEqual(store.restore()[0].position(S).closable,0)
            self.assertEqual(store.restore()[1]["fees"],5.02)
            again = self.observe(store,dict(id="star_201",bars=[entry]))
            self.assertTrue(again["idempotentReplay"])

    def test_stage_residual_requires_whole_settled_holding(self):
        for settled, qty, expected_error in [(False,199,"T_PLUS_1"),(True,198,"QUANTITY_INVALID_STAR"),(True,199,None)]:
            with self.subTest(settled=settled,qty=qty), tempfile.TemporaryDirectory() as root:
                store,_,_=fixtures.ForwardWiringTests.setup_account(self,root,empty=True)
                book,payload,events=store.restore()
                at=datetime.fromisoformat(DAY+"T10:00:00+08:00")
                book.apply("fixture","fixture_inventory",S,"BUY",199,10.,FeeModel().calculate(DAY,"BUY",10.,199),at)
                day="2026-10-23" if settled else DAY
                if settled:
                    book.proxy.calendar.append(datetime.fromisoformat(day).date())
                    book.roll_day(datetime.fromisoformat(day+"T09:50:00+08:00"),True)
                payload.update(nativeState=book.state(),marks=book.proxy.marks,summary=book.summary(),
                               nativeClockAt=book.env.trading_dt.isoformat(),calendar=[d.isoformat() for d in book.proxy.calendar])
                # Artificial inventory injection is private to this temp test.
                store._commit("ISOLATED_SYNTHETIC_INVENTORY_ONLY",payload,events)
                order=dict(id="sell",planId="sell_plan",symbol=S,side="SELL",quantity=qty,limitPrice=10.,
                           expiresAt=day+"T15:00:00+08:00")
                plan=dict(id="sell_plan",classification="FORWARD_PLAN",authorTrack="PRINCIPAL",
                          decisionSavedAt=day+"T10:01:00+08:00",inputKnownAt=day+"T10:00:00+08:00",
                          text="ISOLATED RESIDUAL-SELL BOUNDARY TEST ONLY",orders=[order])
                ref=self.write(root,"sell_plan.json",plan)
                with patch("paperlab.storage.now",return_value=day+"T10:02:00+08:00"):
                    store.commit_plan(ref["path"])
                    if expected_error:
                        with self.assertRaisesRegex(ValueError,expected_error):store.stage_order(order)
                    else:
                        self.assertEqual(store.stage_order(order)["quantity"],199)

    def test_ipo_special_status_unknown_market_and_old_clock_still_block(self):
        for kind, error in [("ipo","IPO_FIRST_FIVE_DAYS"),("st","SPECIAL_STATUS"),("old","QUOTE_SOURCE_CLOCK")]:
            with self.subTest(kind=kind), tempfile.TemporaryDirectory() as root:
                store, _, _ = self.setup_account(root)
                entry = self.sources(root)
                key = "metadataReceipt" if kind=="ipo" else "currentSnapshotReceipt"
                rec = json.loads(Path(entry[key]["path"]).read_text())
                if kind=="ipo": rec["result"]["structuredContent"]["data"]["item"][0]["list_date"] = "2026-10-19"
                elif kind=="st": rec["response"]["data"]["list"][0]["is_st"] = 1
                else: rec["response"]["data"]["list"][0]["source_time"] = "2026-10-21T15:00:00+08:00"
                entry[key] = self.write(root,"denied.json",rec)
                result = self.observe(store,dict(id="blocked",bars=[entry]))
                self.assertIn(error,result["sourceGaps"][0]["reason"])
                self.assertEqual(store.restore()[1]["trades"],[])
        for symbol in ("689001.XSHG","302001.XSHE","830001.XBJ"):
            with self.assertRaisesRegex(ValueError,"ONLY_NORMAL"):
                normal_limit_rule(symbol)

    def test_mainboard_still_rejects_101_and_fills_100(self):
        with tempfile.TemporaryDirectory() as root:
            with self.assertRaisesRegex(ValueError,"QUANTITY_INVALID_SH_MAIN"):
                fixtures.ForwardWiringTests.setup_account(self,root,quantity=101)
        with tempfile.TemporaryDirectory() as root:
            store,_,_=fixtures.ForwardWiringTests.setup_account(self,root)
            result=self.observe(store,dict(id="main",bars=[fixtures.ForwardWiringTests.sources(self,root)]))
            self.assertEqual(len(result["newTrades"]),1)
            self.assertEqual(result["newTrades"][0]["fees"],dict(commission=5.,stamp_tax=0.,transfer_fee=.01))


if __name__ == "__main__": unittest.main(verbosity=2)
