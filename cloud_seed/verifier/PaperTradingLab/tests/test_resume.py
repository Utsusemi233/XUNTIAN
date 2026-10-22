import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from paperlab.replay import Replay
from paperlab.storage import AccountStore, digest, exclusive, now
from test_lab import CALENDAR, S, bar, order, rules, session


class DurableReplayTests(unittest.TestCase):
    def prepare(self, directory):
        r=session(audit_path=Path(directory)/"audit.jsonl")
        r.step();order(r);r.step()
        return r

    def test_restart_open_order_fill_once_and_restore_same_day_tplus1(self):
        with tempfile.TemporaryDirectory() as d:
            old=self.prepare(d)
            r=Replay.resume(d)
            self.assertEqual(r.view(),old.view())
            tip=r.audit_tip
            r.submit("order","order_decision",S,"BUY",100,10.5,"2026-10-20T15:01:00+08:00")
            self.assertEqual(r.audit_tip,tip)
            r.step();self.assertEqual(len(r.trades),1)
            with self.assertRaisesRegex(ValueError,"STALE_WRITER"):
                old.step()
            restored=Replay.resume(d)
            self.assertEqual(restored.book.summary()["cash"],9_998_993.99)
            self.assertEqual(restored.book.position(S).closable,0)
            restored.step();self.assertEqual(len(restored.trades),1)
            self.assertEqual(order(restored,"SELL",limit=9.5,oid="same_day")["reason"],"T_PLUS_1_OR_RESERVED_INVENTORY")

    def test_failure_before_journal_commit_recovers_old_state(self):
        with tempfile.TemporaryDirectory() as d:
            r=self.prepare(d)
            with patch.object(r,"_append_commit",side_effect=OSError("crash before append")):
                with self.assertRaises(OSError):r.step()
            with self.assertRaisesRegex(ValueError,"REOPEN"):
                r.step()
            restored=Replay.resume(d)
            self.assertEqual(len(restored.trades),0)
            restored.step();self.assertEqual(len(restored.trades),1)

    def test_failure_after_durable_trade_before_cache_does_not_duplicate(self):
        with tempfile.TemporaryDirectory() as d:
            r=self.prepare(d)
            with patch("paperlab.replay.write_json",side_effect=OSError("cache disk error after fsync")):
                with self.assertRaises(OSError):r.step()
            restored=Replay.resume(d)
            self.assertEqual(len(restored.trades),1)
            self.assertEqual(restored.orders["order"]["status"],"FILLED")
            restored.step();self.assertEqual(len(restored.trades),1)
            self.assertEqual(restored.book.summary()["cash"],9_998_993.99)
            restored.finish();tip=restored.audit_tip
            again=Replay.resume(d);again.finish();self.assertEqual(again.audit_tip,tip)

    def test_cache_tampering_ignored_but_journal_and_contract_corruption_fail(self):
        with tempfile.TemporaryDirectory() as d:
            r=self.prepare(d)
            Path(d,"resume_state.json").write_text('{"cash":999999999}',encoding="utf-8")
            self.assertEqual(Replay.resume(d).book.summary()["cash"],10_000_000)
            p=Path(d,"audit.jsonl");raw=p.read_bytes();p.write_bytes(raw+b'{"partial":')
            with self.assertRaisesRegex(ValueError,"TRUNCATED"):
                Replay.resume(d)
            self.assertTrue(p.read_bytes().endswith(b'{"partial":'))
            p.write_bytes(raw)
            q=Path(d,"inputs.json");c=json.loads(q.read_text(encoding="utf-8"));c['contract']['capital']=42
            q.write_text(json.dumps(c),encoding="utf-8")
            with self.assertRaisesRegex(ValueError,"INPUTS_INTEGRITY"):
                Replay.resume(d)

    def test_journal_hash_corruption_and_live_writer_lock_fail_closed(self):
        with tempfile.TemporaryDirectory() as d:
            self.prepare(d)
            with exclusive(d):
                with self.assertRaises(FileExistsError):Replay.resume(d)
            p=Path(d,"audit.jsonl");raw=p.read_bytes()
            p.write_bytes(raw.replace(b'10000000.0',b'90000000.0',1))
            with self.assertRaisesRegex(ValueError,"INTEGRITY"):
                Replay.resume(d)

    def test_kernel_lock_released_after_abrupt_process_exit(self):
        with tempfile.TemporaryDirectory() as d:
            code="import os,sys\nfrom paperlab.storage import exclusive\nwith exclusive(sys.argv[1]): os._exit(0)"
            subprocess.run([sys.executable,"-c",code,d],check=True,timeout=20)
            with exclusive(d):pass


class ForwardIntentTests(unittest.TestCase):
    def fixture(self, directory):
        store=AccountStore(Path(directory)/"account");store.init_or_restore()
        stamp=now()
        terms=dict(id="future_order",planId="future_plan",symbol="600029.XSHG",side="BUY",quantity=100,
                   limitPrice=10.,expiresAt=(datetime.fromisoformat(stamp)+timedelta(days=1)).isoformat())
        plan=dict(id="future_plan",classification="FORWARD_PLAN",authorTrack="PRINCIPAL",
                  decisionSavedAt=stamp,inputKnownAt=stamp,text="ISOLATED TEST FIXTURE ONLY",orders=[terms])
        p=Path(directory)/"plan.json";p.write_text(json.dumps(plan),encoding="utf-8")
        return store,p,terms

    def test_plan_and_staged_order_restart_exactly_once_cash_not_reset(self):
        with tempfile.TemporaryDirectory() as d:
            store,p,terms=self.fixture(d)
            saved=store.commit_plan(p);staged=store.stage_order(terms)
            restored=AccountStore(store.directory)
            self.assertEqual(restored.commit_plan(p),saved)
            self.assertEqual(restored.stage_order(terms),staged)
            book,payload,events=restored.restore()
            self.assertEqual(len(events),3);self.assertEqual(len(payload["orders"]),1)
            self.assertEqual(book.summary()["cash"],10_000_000)
            self.assertEqual(len(payload["trades"]),0)
            changed=dict(terms,quantity=200)
            with self.assertRaisesRegex(ValueError,"CONFLICT"):
                restored.stage_order(changed)

    def test_uncertain_plan_commit_resumes_and_rejects_synthetic_backfill(self):
        with tempfile.TemporaryDirectory() as d:
            store,p,terms=self.fixture(d)
            with patch("paperlab.storage.write_json",side_effect=OSError("cache write failed")):
                with self.assertRaises(OSError):store.commit_plan(p)
            self.assertEqual(store.commit_plan(p)["id"],"future_plan")
            self.assertEqual(len(store.read_events()),2)
            plan=json.loads(p.read_text(encoding="utf-8"));plan.update(id="synthetic",classification="SYNTHETIC")
            p.write_text(json.dumps(plan),encoding="utf-8")
            with self.assertRaisesRegex(ValueError,"ONLY_FORWARD"):
                store.commit_plan(p)
            self.assertEqual(len(store.read_events()),2)

    def test_exchange_identity_and_quantity_not_guessed_when_staging(self):
        for fields,reason in [({"symbol":"600029.XSHE"},"ONLY_NORMAL_SH_SZ"),
                              ({"quantity":101},"QUANTITY_INVALID"),
                              ({"limitPrice":True},"INVALID_ORDER_TERMS")]:
            with self.subTest(fields=fields),tempfile.TemporaryDirectory() as d:
                store,p,terms=self.fixture(d)
                plan=json.loads(p.read_text(encoding="utf-8"));terms.update(fields);plan["orders"]=[terms]
                p.write_text(json.dumps(plan),encoding="utf-8");store.commit_plan(p)
                with self.assertRaisesRegex(ValueError,reason):store.stage_order(terms)


if __name__=="__main__":unittest.main(verbosity=2)
