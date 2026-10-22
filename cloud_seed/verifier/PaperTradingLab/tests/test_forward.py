"""Isolated fabricated source receipts/clock only; never uses formal account."""
import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from paperlab.forward import observe_once
from paperlab.storage import AccountStore, digest

DAY="2026-10-22"
S="600029.XSHG"


class ForwardWiringTests(unittest.TestCase):
    def write(self,root,name,value):
        p=Path(root)/name;p.write_text(json.dumps(value),encoding="utf-8")
        return {"path":str(p),"sha256":digest(p.read_bytes())}

    def setup_account(self,root,quantity=100,limit=10.1,empty=False):
        store=AccountStore(Path(root)/"isolated_account")
        with patch("paperlab.storage.now",return_value=DAY+"T09:50:00+08:00"):
            store.init_or_restore()
        order=dict(id="o1",planId="p1",symbol=S,side="BUY",quantity=quantity,limitPrice=limit,
                   expiresAt=DAY+"T15:00:00+08:00")
        plan=dict(id="p1",classification="FORWARD_PLAN",authorTrack="PRINCIPAL",decisionSavedAt=DAY+"T09:51:00+08:00",
                  inputKnownAt=DAY+"T09:50:00+08:00",text="ISOLATED MECHANISM TEST; text must never create orders.",
                  orders=[] if empty else [order])
        ref=self.write(root,"plan.json",plan)
        with patch("paperlab.storage.now",return_value=DAY+"T09:52:00+08:00"):
            store.commit_plan(ref["path"])
        if not empty:
            with patch("paperlab.storage.now",return_value=DAY+"T09:59:00+08:00"):
                store.stage_order(order)
        return store,order,plan

    def sources(self,root,mode=0):
        def raw(endpoint,rows,at,**extra):
            return dict(url="https://api.zizizaizai.com"+endpoint,httpStatus=200,completedAt=DAY+at,
                        response=dict(code=200,data=dict(list=rows,**extra)))
        def mcp(provider,tool,items,at="T09:55:00+08:00",args=None):
            return dict(provider=provider,tool=tool,completedAt=DAY+at,arguments=args or {},
                        result=dict(structuredContent=dict(code=0,data=dict(item=items))))
        bar=dict(code="600029.SH",trade_time="202610221002",open=10.,high=10.2,low=9.8,close=10.,vol=100000,amount=1000000.)
        m=raw("/v3/market/kline/minute/600029.SH",[bar],"T10:02:01+08:00",**({"candle_mode":mode} if mode is not None else {}))
        quote=dict(ts_code="600029.SH",source_time=DAY+"T10:02:01+08:00",is_paused=0,is_st=0,
                   high_limit=11.,low_limit=9.,pre_close=10.,close=10.,ask_price1=10.,bid_price1=9.99)
        current=raw("/v3/market/kline/realtime",[quote],"T10:02:02+08:00")
        pre=copy.deepcopy(quote);pre["source_time"]=DAY+"T09:58:59+08:00"
        acceptance=raw("/v3/market/kline/realtime",[pre],"T09:58:59+08:00")
        calendar=mcp("fuyao-a-share","get_a_share_calendar_trading_days",
                     [dict(date="202610"+str(d)) for d in [12,13,14,15,16,19,20,21,22]])
        metadata=mcp("fuyao-meta","get_meta_tickers_search",[dict(thscode="600029.SH",asset_type="a-share",currency="CNY",
                     exchange="SH",list_date="2003-07-25",end_date=None,last_trade_date=None)])
        actions=mcp("fuyao-a-share","get_a_share_corporate_actions_adjustment_factors",[],
                    args={"thscode":"600029.SH","from":DAY,"to":DAY})
        return dict(symbol=S,endAt=DAY+"T10:02:00+08:00",
                    minuteReceipt=self.write(root,"minute.json",m),calendarReceipt=self.write(root,"calendar.json",calendar),
                    metadataReceipt=self.write(root,"metadata.json",metadata),
                    currentSnapshotReceipt=self.write(root,"current.json",current),
                    acceptanceByOrder={"o1":self.write(root,"acceptance.json",acceptance)},
                    actionsBySymbol={S:self.write(root,"actions.json",actions)})

    def observe(self,store,request,clock="T10:02:03+08:00"):
        with patch("paperlab.forward.now",return_value=DAY+clock):
            return observe_once(store,request)

    def test_empty_plan_archives_exact_bytes_and_never_parses_text_to_orders(self):
        with tempfile.TemporaryDirectory() as root:
            store,_,_=self.setup_account(root,empty=True)
            result=self.observe(store,{"id":"empty","bars":[]})
            book,p,_=store.restore()
            self.assertEqual(Path(p["plans"]["p1"]["sourceBytesArchive"]).read_bytes(),Path(root,"plan.json").read_bytes())
            self.assertEqual(result["status"],"NO_ACTIVE_ORDERS")
            self.assertEqual(p["orders"],[]);self.assertEqual(p["trades"],[])
            self.assertEqual(book.summary()["cash"],10_000_000)

    def test_exact_source_bridge_fill_restart_and_duplicate_bar_once(self):
        with tempfile.TemporaryDirectory() as root:
            store,_,_=self.setup_account(root);entry=self.sources(root)
            request={"id":"obs1","bars":[entry]}
            r=self.observe(store,request)
            self.assertEqual(len(r["newTrades"]),1)
            self.assertEqual(r["newTrades"][0]["executionPrice"],10.01)
            restarted=AccountStore(store.directory);before=restarted.read_events()[-1]["hash"]
            duplicate=self.observe(restarted,request)
            self.assertTrue(duplicate["idempotentReplay"]);self.assertFalse(duplicate["appliedThisCall"])
            self.assertEqual(restarted.read_events()[-1]["hash"],before)
            repeat=self.observe(restarted,{"id":"obs2","bars":[entry]})
            self.assertEqual(repeat["evaluations"][0]["reason"],"DUPLICATE_BAR_NOT_REAPPLIED")
            book,p,_=restarted.restore()
            self.assertEqual(len(p["trades"]),1);self.assertEqual(p["fees"],5.01)
            self.assertEqual(book.summary()["cash"],9_998_993.99)
            self.assertEqual(book.position(S).closable,0)
            self.assertEqual(p["orders"][0]["reservedCash"],0)

    def test_known_true_does_not_replace_original_source_or_adjustment(self):
        with tempfile.TemporaryDirectory() as root:
            store,_,_=self.setup_account(root)
            r=self.observe(store,{"id":"flags","bars":[dict(symbol=S,endAt=DAY+"T10:02:00+08:00",known=True,
                              adjustmentKnown=True,statusKnown=True,corporateActionsClear=True)]})
            self.assertIn("RECEIPT_PATH_AND_SHA256_REQUIRED",r["sourceGaps"][0]["reason"])
            entry=self.sources(root,mode=None);entry["known"]=True
            r=self.observe(store,{"id":"no_mode","bars":[entry]})
            self.assertEqual(r["sourceGaps"][0]["reason"],"MINUTE_REQUEST_AND_PRICE_BASIS_NOT_BOUND")
            self.assertEqual(store.restore()[1]["trades"],[])

    def test_old_seen_bar_hash_mismatch_and_missing_status_are_not_filled(self):
        with tempfile.TemporaryDirectory() as root:
            store,_,_=self.setup_account(root);entry=self.sources(root)
            old=copy.deepcopy(entry);old["endAt"]="2026-10-20T10:02:00+08:00"
            self.assertEqual(self.observe(store,{"id":"old","bars":[old]})["sourceGaps"][0]["reason"],"BAR_BEFORE_ACCOUNT_CREATION")
            broken=copy.deepcopy(entry);broken["minuteReceipt"]["sha256"]="0"*64
            self.assertEqual(self.observe(store,{"id":"hash","bars":[broken]})["sourceGaps"][0]["reason"],"SOURCE_RECEIPT_HASH_MISMATCH")
            record=json.loads(Path(entry["currentSnapshotReceipt"]["path"]).read_text())
            del record["response"]["data"]["list"][0]["source_time"]
            entry["currentSnapshotReceipt"]=self.write(root,"current_bad_time.json",record)
            self.assertEqual(self.observe(store,{"id":"time","bars":[entry]})["sourceGaps"][0]["reason"],"QUOTE_SOURCE_TIME_REQUIRED_NOT_FETCH_TIME")
            self.assertEqual(store.restore()[1]["trades"],[])

    def test_expiry_releases_reserve_without_market_and_before_next_stage(self):
        with tempfile.TemporaryDirectory() as root:
            store,_,_=self.setup_account(root,quantity=900000)
            result=self.observe(store,{"id":"expire","bars":[]},"T15:01:00+08:00")
            self.assertEqual(result["expiredOrderIds"],["o1"]);self.assertEqual(result["reservedCash"],0)
            self.assertEqual(store.restore()[1]["orders"][0]["status"],"EXPIRED")
            self.assertEqual(store.restore()[0].summary()["cash"],10_000_000)
        with tempfile.TemporaryDirectory() as root:
            store,first,plan=self.setup_account(root,quantity=900000)
            second=dict(first,id="o2",planId="p2",expiresAt=DAY+"T16:00:00+08:00")
            plan2=dict(plan,id="p2",decisionSavedAt=DAY+"T15:01:00+08:00",orders=[second])
            file=self.write(root,"p2.json",plan2)
            with patch("paperlab.storage.now",return_value=DAY+"T15:02:00+08:00"):
                store.commit_plan(file["path"]);store.stage_order(second)
            self.assertEqual([o["status"] for o in store.restore()[1]["orders"]],["EXPIRED","STAGED_AWAITING_EXECUTION_EVIDENCE"])

    def test_committed_trade_survives_cache_failure_and_retry_does_not_reapply(self):
        with tempfile.TemporaryDirectory() as root:
            store,_,_=self.setup_account(root);request={"id":"uncertain","bars":[self.sources(root)]}
            with patch("paperlab.storage.write_json",side_effect=OSError("cache failed after append")):
                with self.assertRaises(OSError):self.observe(store,request)
            restarted=AccountStore(store.directory)
            result=self.observe(restarted,request)
            self.assertTrue(result["idempotentReplay"])
            book,p,_=restarted.restore();self.assertEqual(len(p["trades"]),1)
            self.assertEqual(book.summary()["cash"],9_998_993.99)

    def test_cancel_releases_reserve_and_same_id_cannot_reopen(self):
        with tempfile.TemporaryDirectory() as root:
            store,order,_=self.setup_account(root)
            cancelled=store.cancel_order("o1")
            self.assertEqual(cancelled["status"],"CANCELLED");self.assertEqual(cancelled["reservedCash"],0)
            with patch("paperlab.storage.now",return_value=DAY+"T10:00:00+08:00"):
                self.assertEqual(store.stage_order(order)["status"],"CANCELLED")
            self.assertEqual(self.observe(store,{"id":"after_cancel","bars":[self.sources(root)]})["newTrades"],[])

    def test_price_cage_changed_bar_and_intraday_corporate_action_scope(self):
        with tempfile.TemporaryDirectory() as root:
            store,_,_=self.setup_account(root,limit=10.5);entry=self.sources(root)
            result=self.observe(store,{"id":"cage","bars":[entry]})
            self.assertEqual(result["evaluations"][0]["reason"],"ORDER_OUTSIDE_ACCEPTANCE_PRICE_CAGE")
            self.assertEqual(result["newTrades"],[])
            record=json.loads(Path(entry["minuteReceipt"]["path"]).read_text())
            record["response"]["data"]["list"][0]["close"]=10.05
            entry["minuteReceipt"]=self.write(root,"revised_minute.json",record)
            result=self.observe(store,{"id":"revision","bars":[entry]})
            self.assertEqual(result["evaluations"][0]["reason"],"SOURCE_REVISION_NOT_RETRO_FILLED")
        with tempfile.TemporaryDirectory() as root:
            store,_,_=self.setup_account(root);entry=self.sources(root);entry["actionsBySymbol"]={}
            r=self.observe(store,{"id":"no_actions","bars":[entry]})
            self.assertEqual(len(r["newTrades"]),1)
            self.assertEqual(r["corporateActionScopes"][0]["scope"],"NO_CARRY_INVENTORY_ADJUSTMENT_REQUIRED")


if __name__=="__main__":unittest.main(verbosity=2)
