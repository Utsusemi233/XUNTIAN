import copy
import json
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch

from paperlab.native import NativeBook
from paperlab.storage import AccountStore, exclusive
from paperlab.replay import FeeModel, Replay

S = "600000.XSHG"
CALENDAR = ["2026-10-19", "2026-10-20", "2026-10-21", "2026-10-22", "2026-10-23", "2026-10-26"]


def bar(index, day="2026-10-20", symbol=S, **changes):
    end = datetime.fromisoformat(day + "T09:31:00+08:00") + timedelta(minutes=index)
    e = dict(id=f"{symbol}_{end.isoformat()}", kind="BAR", symbol=symbol,
             startAt=(end-timedelta(minutes=1)).isoformat(), endAt=end.isoformat(),
             sourceOccurredAt=end.isoformat(), historicalAvailableAt=(end+timedelta(seconds=1)).isoformat(),
             actualObtainedAt="2026-10-22T01:00:00+08:00", availabilityEvidence="SYNTHETIC_FIXTURE",
             open=10., high=10.2, low=9.8, close=10., volume=100_000,
             volumeUnit="SHARES_VERIFIED", tradeStatus="TRADING", adjustment="UNADJUSTED_VERIFIED",
             session="CONTINUOUS")
    e.update(changes)
    return e


def rules(symbol=S, day="2026-10-20", **changes):
    r = dict(historicalAvailableAt=day + "T09:00:00+08:00", evidence="SYNTHETIC_RULE_FIXTURE",
             market="SH_MAIN", listingAndEligibilityVerified=True, corporateActionsClear=True,
             maximumLimitQuantity=1_000_000, specialStatus="NORMAL_VERIFIED", orderAcceptanceVerified=True,
             minimumQuantity=100, quantityIncrement=100, tickSize=.01, limitUp=11., limitDown=9.)
    r.update(changes)
    return {symbol: {day: r}}


def session(events=None, **kwargs):
    return Replay(events or [bar(i) for i in range(4)], "2026-10-20T09:29:00+08:00", CALENDAR,
                  rules=kwargs.pop("rules", rules()), corporate_actions_clear_days=CALENDAR, **kwargs)


def order(r, side="BUY", qty=100, limit=10.5, oid="order", track="MECHANISM_ONLY", symbol=S):
    r.freeze(oid+"_decision", track, "SYNTHETIC MECHANISM TEST ONLY", r.view()["inputHash"])
    return r.submit(oid, oid+"_decision", symbol, side, qty, limit, r.clock.date().isoformat()+"T15:01:00+08:00")


class NativePersistenceTests(unittest.TestCase):
    def test_real_portfolio_create_restore_and_no_reset(self):
        with tempfile.TemporaryDirectory() as d:
            store = AccountStore(d)
            first = store.init_or_restore()
            second = store.init_or_restore()
            self.assertTrue(first["createdThisCall"])
            self.assertFalse(second["createdThisCall"])
            self.assertEqual(first["journalTip"], second["journalTip"])
            self.assertEqual(second["summary"]["nativePortfolioClass"], "rqalpha.portfolio.Portfolio")
            self.assertEqual(second["summary"]["cash"], 10_000_000)
            self.assertEqual(second["summary"]["positions"], [])

    def test_snapshot_is_cache_and_journal_tamper_fails(self):
        with tempfile.TemporaryDirectory() as d:
            store = AccountStore(d); first = store.init_or_restore()
            Path(d, "state.json").write_text('{"cash":900000000}', encoding="utf-8")
            self.assertEqual(store.init_or_restore()["summary"]["cash"], 10_000_000)
            store.journal.write_bytes(store.journal.read_bytes().replace(b'10000000.0', b'20000000.0', 1))
            with self.assertRaisesRegex(ValueError, "INTEGRITY"):
                store.restore()

    def test_partial_journal_and_writer_conflict_fail(self):
        with tempfile.TemporaryDirectory() as d:
            store = AccountStore(d); store.init_or_restore()
            with exclusive(d):
                with self.assertRaises(FileExistsError):
                    store.init_or_restore()
            store.journal.write_bytes(store.journal.read_bytes()[:-1])
            with self.assertRaisesRegex(ValueError, "TRUNCATED"):
                store.restore()

    def test_native_trade_roundtrip_dedupe_and_inventory(self):
        b = NativeBook("2026-10-20", CALENDAR, marks={S:10.})
        time = datetime.fromisoformat("2026-10-20T09:35:01+08:00")
        fee = FeeModel().calculate("2026-10-20", "BUY", 10., 100)
        b.apply("o", "exec", S, "BUY", 100, 10., fee, time)
        b.apply("o", "exec", S, "BUY", 100, 10., fee, time)
        self.assertEqual(b.summary()["cash"], 9_998_994.99)
        c = NativeBook("2026-10-20", CALENDAR, marks={S:10.}, state=b.state())
        self.assertEqual(c.summary(), b.summary())
        self.assertEqual(c.position(S).closable, 0)
        c.roll_day(datetime.fromisoformat("2026-10-21T09:00:00+08:00"), True)
        self.assertEqual(c.position(S).closable, 100)


class TimeAndBranchTests(unittest.TestCase):
    def test_future_price_and_news_hidden_and_view_detached(self):
        future = bar(3, close=999., high=999.)
        news = dict(id="future_news", kind="NEWS", text="SECRET_FUTURE", sourceOccurredAt=future["endAt"],
                    historicalAvailableAt=future["historicalAvailableAt"], actualObtainedAt=future["actualObtainedAt"],
                    availabilityEvidence="SYNTHETIC_FIXTURE")
        r = session([bar(0), future, news]); self.assertEqual(r.view()["events"], [])
        r.step(); view = r.view()
        self.assertNotIn("999", json.dumps(view)); self.assertNotIn("SECRET_FUTURE", json.dumps(view))
        view["events"][0]["close"] = 777
        self.assertEqual(r.history(S)[0]["close"], 10.)
        with self.assertRaisesRegex(ValueError, "FUTURE_READ"):
            r.history(S, future["historicalAvailableAt"])
        r.step(); self.assertEqual(len(r.view()["events"]), 3)
        self.assertEqual(r.history(S)[-1]["close"], 999.)

    def test_completed_bar_and_timestamp_provenance_required(self):
        with self.assertRaisesRegex(ValueError, "AVAILABILITY|INCOMPLETE"):
            session([bar(0, historicalAvailableAt="2026-10-20T09:30:30+08:00")])
        with self.assertRaisesRegex(ValueError, "PROVENANCE"):
            session([bar(0, availabilityEvidence=None)])
        with self.assertRaisesRegex(ValueError, "TIMEZONE"):
            session([bar(0, sourceOccurredAt="2026-10-20T09:31:00")])

    def test_frozen_decision_cannot_be_backfilled_or_mutated(self):
        r = session(); r.step(); h=r.view()["inputHash"]
        r.freeze("d", "INDEPENDENT", "first", h)
        with self.assertRaisesRegex(ValueError, "CONFLICT"):
            r.freeze("d", "INDEPENDENT", "rewritten after thought", h)
        with self.assertRaisesRegex(ValueError, "FUTURE_INPUT"):
            r.freeze("future", "INDEPENDENT", "x", "fake")
        r.step()
        with self.assertRaisesRegex(ValueError, "CURRENT_FROZEN"):
            r.submit("o", "d", S, "BUY", 100, 10.5, "2026-10-20T15:00:00+08:00")

    def test_jj_requires_anchor_actual_file_read_and_same_cutoff(self):
        r = session(); r.step(); h = r.view()["inputHash"]
        r.freeze("ind", "INDEPENDENT", "synthetic independent", h)
        with self.assertRaisesRegex(ValueError, "ACTUAL_JJ_READ"):
            r.freeze("jj", "JJ", "synthetic branch", h, "ind")
        with tempfile.TemporaryDirectory() as d:
            p=Path(d,"fixture.md"); p.write_text("Synthetic JJ fixture, not actual JJ learning.", encoding="utf-8")
            r.record_j_read("ind",p)
        r.freeze("jj", "JJ", "synthetic branch", h, "ind")
        self.assertFalse(r.decisions["jj"]["blind"])
        self.assertEqual(r.decisions["ind"]["datasetAndCostHash"],r.decisions["jj"]["datasetAndCostHash"])
        r.step()
        with self.assertRaisesRegex(ValueError,"MISMATCH"):
            r.freeze("jj_late", "JJ", "late input", r.view()["inputHash"], "ind")

    def test_input_manifest_matches_only_identical_data_rules_and_cost(self):
        a,b = session(),session()
        self.assertEqual(a.manifest_hash,b.manifest_hash)
        c=session(fees=FeeModel(slippage_bps=10))
        self.assertNotEqual(a.manifest_hash,c.manifest_hash)

    def test_daily_close_signal_cannot_fill_same_day(self):
        one = bar(0, startAt="2026-10-20T09:30:00+08:00", endAt="2026-10-20T15:00:00+08:00",
                  sourceOccurredAt="2026-10-20T15:00:00+08:00", historicalAvailableAt="2026-10-20T15:00:01+08:00")
        two = dict(one, id="daily2", startAt="2026-10-21T09:30:00+08:00", endAt="2026-10-21T15:00:00+08:00",
                   sourceOccurredAt="2026-10-21T15:00:00+08:00", historicalAvailableAt="2026-10-21T15:00:01+08:00")
        r=session([one,two]); r.step(); order(r)
        self.assertEqual(len(r.trades),0)
        r.step(); self.assertEqual(len(r.trades),0)  # DAY expiry; new plan required next day
        self.assertEqual(r.orders["order"]["status"],"EXPIRED")


class ExecutionTests(unittest.TestCase):
    def fill(self, **kwargs):
        r=session(**kwargs); r.step(); order(r); r.step(); r.step(); return r

    def test_no_same_or_started_bar_then_later_fill(self):
        r=session(); r.step(); order(r)
        self.assertEqual(len(r.trades),0)
        r.step(); self.assertEqual(len(r.trades),0)
        self.assertEqual(r.evaluations[-1]["reason"],"PRE_SUBMISSION_OR_IN_PROGRESS_BAR")
        r.step(); self.assertEqual(len(r.trades),1)
        t=r.trades[0]
        self.assertGreater(t["simulatedExecutionAt"],t["earliestExecutionAt"])
        self.assertEqual(t["signalPrice"],10.)
        self.assertEqual(t["executionPrice"],10.01)
        self.assertEqual(r.book.summary()["cash"],9_998_993.99)
        self.assertAlmostEqual(r.book.summary()["totalValue"],9_999_993.99)

    def test_tplus1_same_day_rejected_next_verified_day_sellable(self):
        rs=rules(); rs[S].update(rules(day="2026-10-21")[S])
        r=self.fill(events=[bar(i) for i in range(4)]+[bar(i,day="2026-10-21") for i in range(4)],rules=rs)
        self.assertEqual(order(r,"SELL",limit=9.5,oid="same_day")["reason"],"T_PLUS_1_OR_RESERVED_INVENTORY")
        r.step(); r.step()  # last first-day bar then next day first bar
        self.assertEqual(r.book.position(S).closable,100)
        order(r,"SELL",limit=9.5,oid="next_day")
        r.step(); r.step()
        self.assertEqual(len(r.trades),2)
        self.assertEqual(r.trades[-1]["fees"],{"commission":5.0,"stamp_tax":.5,"transfer_fee":.01})
        self.assertEqual(r.book.summary()["positions"],[])
        self.assertEqual(r.report()["fees"],10.52)
        self.assertEqual(r.book.summary()["cash"],9_999_987.48)

    def test_order_id_idempotency_and_conflict(self):
        r=self.fill(); o=r.orders["order"]; before=r.book.summary()
        r.submit("order","order_decision",S,"BUY",100,10.5,"2026-10-20T15:01:00+08:00")
        self.assertEqual(r.book.summary(),before); self.assertEqual(len(r.trades),1)
        with self.assertRaisesRegex(ValueError,"CONFLICT"):
            r.submit("order","order_decision",S,"BUY",200,10.5,"2026-10-20T15:01:00+08:00")

    def test_cash_reservation_and_fees_prevent_overdraft(self):
        r=session(capital=1000.);r.step()
        self.assertEqual(order(r,limit=10.)["reason"],"INSUFFICIENT_CASH_INCLUDING_FEES")
        r=session(capital=2200.); r.step(); order(r,oid="a"); order(r,oid="b")
        self.assertEqual(order(r,oid="c")["reason"],"INSUFFICIENT_CASH_INCLUDING_FEES")

    def test_main_star_lot_and_tick(self):
        r=session();r.step();self.assertEqual(order(r,qty=101)["reason"],"LOT_SIZE")
        r=session(rules=rules(market="STAR",minimumQuantity=200,quantityIncrement=1));r.step()
        self.assertEqual(order(r,qty=199,oid="bad")["reason"],"LOT_SIZE")
        self.assertEqual(order(r,qty=201,oid="ok")["status"],"OPEN")
        r=session();r.step();order(r,limit=10.505);r.step();r.step()
        self.assertEqual(r.evaluations[-1]["reason"],"ORDER_PRICE_OFF_TICK")

    def test_missing_status_adjustment_volume_and_rules_fail_closed(self):
        for changes, reason in [({"tradeStatus":"UNKNOWN"},"TRADING_STATUS_UNKNOWN"),
                                ({"tradeStatus":"SUSPENDED"},"SUSPENDED"),
                                ({"adjustment":"UNKNOWN"},"PRICE_ADJUSTMENT_UNKNOWN"),
                                ({"volumeUnit":"UNKNOWN"},"VOLUME_UNIT_UNKNOWN"),
                                ({"volume":0},"NO_TRADES"),
                                ({"session":"AUCTION"},"AUCTION_OR_SESSION_UNSUPPORTED")]:
            with self.subTest(reason=reason):
                r=self.fill(events=[bar(0),bar(1),bar(2,**changes)])
                self.assertEqual(len(r.trades),0);self.assertEqual(r.evaluations[-1]["reason"],reason)
        r=self.fill(rules={});self.assertEqual(r.evaluations[-1]["reason"],"TRADING_RULES_UNKNOWN")

    def test_limits_queue_and_unmarketable_limit(self):
        r=self.fill(events=[bar(0),bar(1),bar(2,open=11.,high=11.,low=11.,close=11.)])
        self.assertEqual(r.evaluations[-1]["reason"],"LIMIT_UP_QUEUE_UNKNOWN")
        r=session();r.step();order(r,limit=9.9);r.step();r.step()
        self.assertEqual(r.evaluations[-1]["reason"],"LIMIT_NOT_MARKETABLE_AT_EXECUTION")

    def test_participation_capacity_shared_by_orders(self):
        r=session(events=[bar(0),bar(1),bar(2,volume=10000)])
        r.step();order(r,oid="a");order(r,oid="b");r.step();r.step()
        self.assertEqual(len(r.trades),1)
        self.assertEqual(r.evaluations[-1]["reason"],"PARTICIPATION_CAP_NO_FULL_FILL")

    def test_future_rules_and_corporate_actions_block(self):
        r=self.fill(rules=rules(historicalAvailableAt="2026-10-20T10:00:00+08:00"))
        self.assertEqual(r.evaluations[-1]["reason"],"FUTURE_RULES_DENIED")
        r=self.fill(rules=rules(corporateActionsClear=False))
        self.assertEqual(r.evaluations[-1]["reason"],"CORPORATE_ACTIONS_UNKNOWN")
        r=self.fill(events=[bar(i) for i in range(3)]+[bar(0,day="2026-10-21")])
        r.clear_days=frozenset();before=r.clock
        with self.assertRaisesRegex(ValueError,"CORPORATE_ACTIONS_UNKNOWN"):
            r.step()
        self.assertEqual(r.clock,before)

    def test_calendar_gap_and_end_of_data_unfilled(self):
        r=session(events=[bar(0,day="2026-10-24")])
        with self.assertRaisesRegex(ValueError,"NOT_A_VERIFIED"):
            r.step()
        r=session(events=[bar(0)]);r.step();order(r);r.finish()
        self.assertEqual(r.orders["order"]["status"],"UNFILLED_END_OF_DATA")

    def test_fee_effective_dates_and_adverse_tick_rounding(self):
        f=FeeModel()
        self.assertEqual(f.calculate("2023-08-25","SELL",10.,10000)["stamp_tax"],100.)
        self.assertEqual(f.calculate("2023-08-28","SELL",10.,10000)["stamp_tax"],50.)
        self.assertEqual(f.calculate("2022-07-01","BUY",10.,10000)["transfer_fee"],1.)
        self.assertEqual(f.calculate("2026-10-20","BUY",10.,10000)["stamp_tax"],0.)
        self.assertEqual(f.execution_price(10.,"BUY",.01),10.01)
        self.assertEqual(f.execution_price(10.,"SELL",.01),9.99)
        with self.assertRaisesRegex(ValueError,"UNSUPPORTED"):
            f.calculate("2010-01-01","BUY",10.,100)

    def test_sell_limit_down_unknown_queue_and_maximum_quantity(self):
        rs=rules();rs[S].update(rules(day="2026-10-21")[S])
        r=self.fill(events=[bar(i) for i in range(3)]+[bar(i,day="2026-10-21") for i in range(2)]
                           +[bar(2,day="2026-10-21",open=9.,high=9.,low=9.,close=9.)],rules=rs)
        r.step();order(r,"SELL",limit=9.,oid="sell");r.step();r.step()
        self.assertEqual(len(r.trades),1)
        self.assertEqual(r.evaluations[-1]["reason"],"LIMIT_DOWN_QUEUE_UNKNOWN")
        r=session(rules=rules(maximumLimitQuantity=100));r.step()
        self.assertEqual(order(r,qty=200)["reason"],"MAXIMUM_ORDER_QUANTITY_OR_UNKNOWN")

    def test_checkpoint_restore_preserves_same_day_tplus1_and_execution_dedupe(self):
        r=self.fill()
        with tempfile.TemporaryDirectory() as d:
            p=Path(d,"checkpoint.json");r.save_checkpoint(p)
            restored=session();restored.restore_checkpoint(p)
            self.assertEqual(restored.book.summary(),r.book.summary())
            self.assertEqual(restored.book.position(S).closable,0)
            restored.step();self.assertEqual(len(restored.trades),1)
            self.assertEqual(order(restored,"SELL",limit=9.5,oid="sell")["reason"],"T_PLUS_1_OR_RESERVED_INVENTORY")

    def test_journal_freeze_precedes_later_market_release(self):
        with tempfile.TemporaryDirectory() as d:
            r=session(audit_path=Path(d,"audit.jsonl"));r.step();order(r);r.step();r.step()
            rows=[json.loads(x) for x in Path(d,"audit.jsonl").read_text(encoding="utf-8").splitlines()]
            kinds=[x["kind"] for x in rows]
            self.assertLess(kinds.index("DECISION_FROZEN"), kinds.index("ORDER_COMMITTED"))
            self.assertEqual(rows[2]["payload"]["logicalDecisionAt"],"2026-10-20T09:31:01+08:00")
            self.assertEqual(rows[-1]["logicalAt"],"2026-10-20T09:33:01+08:00")


class InstalledEngineTests(unittest.TestCase):
    def test_installed_defaults_and_daily_next_bar_actual_downgrade(self):
        import rqalpha.mod.rqalpha_mod_sys_simulation.mod as mod
        from rqalpha.const import MATCHING_TYPE, RUN_TYPE
        self.assertEqual(mod.SimulationMod.parse_matching_type(None,"1m"), MATCHING_TYPE.CURRENT_BAR_CLOSE)
        self.assertEqual(mod.SimulationMod.parse_matching_type("next_bar","1m"), MATCHING_TYPE.NEXT_BAR_OPEN)
        env=NS(config=NS(base=NS(frequency="1d",run_type=RUN_TYPE.BACKTEST,margin_multiplier=1.,
                                partial_fill_on_insufficient_cash=False)),set_broker=lambda x:None,
               set_event_source=lambda x:None,add_frontend_validator=lambda x:None)
        config=NS(matching_type="next_bar",signal=False,management_fee=None)
        with patch.object(mod,"SimulationBroker"),patch.object(mod,"SimulationEventSource"):
            mod.SimulationMod().start_up(env,config)
        self.assertEqual(config.matching_type,MATCHING_TYPE.CURRENT_BAR_CLOSE)


if __name__ == "__main__":
    unittest.main(verbosity=2)
