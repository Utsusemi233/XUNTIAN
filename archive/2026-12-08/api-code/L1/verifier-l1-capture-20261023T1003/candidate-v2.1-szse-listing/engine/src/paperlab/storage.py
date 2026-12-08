"""Small append-only hash chain; journal authoritative, snapshot rebuildable."""
import hashlib
import json
import os
from contextlib import contextmanager
from datetime import datetime, timezone, timedelta
from pathlib import Path

from .native import NativeBook
from .input_paths import resolve_input_path
from .execution_timing import TIMING_GUARD, check_stage_time

TZ = timezone(timedelta(hours=8))
ACCOUNT_ID = "paper_cny_10000000_v1"


def now():
    return datetime.now(TZ).isoformat(timespec="microseconds")


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(value):
    return hashlib.sha256(value if isinstance(value, bytes) else canonical(value).encode("utf-8")).hexdigest()


def read_plan_source_bytes(plan_path, expected_sha256=None):
    path = resolve_input_path(plan_path, expected_sha256)
    raw = path.read_bytes()
    if expected_sha256 and digest(raw) != expected_sha256.lower():
        raise ValueError("PLAN_SOURCE_BYTES_HASH_MISMATCH")
    return raw


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n")
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


@contextmanager
def exclusive(directory):
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    lock = directory / "writer.lock"
    # Kernel locks survive neither process death nor reboot. Keep the inode;
    # unlink/recreate of a live lock file would permit two concurrent writers.
    fd = os.open(lock, os.O_CREAT | os.O_RDWR)
    locked = False
    try:
        if os.fstat(fd).st_size == 0:
            os.write(fd, b" ")
        os.lseek(fd, 0, os.SEEK_SET)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise FileExistsError("WRITER_LOCK_BUSY") from exc
        locked = True
        yield
    finally:
        if locked:
            os.lseek(fd, 0, os.SEEK_SET)
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)


class AccountStore:
    def __init__(self, directory):
        self.directory = Path(directory)
        self.journal = self.directory / "journal.jsonl"

    def read_events(self):
        if not self.journal.exists():
            return []
        data = self.journal.read_bytes()
        if not data or not data.endswith(b"\n"):
            raise ValueError("JOURNAL_TRUNCATED_OR_EMPTY")
        previous = "0" * 64
        rows = []
        for line in data.splitlines():
            event = json.loads(line)
            body = {k: v for k, v in event.items() if k != "hash"}
            if event["previousHash"] != previous or event["sequence"] != len(rows) + 1 or digest(body) != event["hash"]:
                raise ValueError("JOURNAL_INTEGRITY_FAILURE")
            if digest(event["payload"]["nativeState"].encode()) != event["payload"]["nativeStateSha256"]:
                raise ValueError("NATIVE_STATE_INTEGRITY_FAILURE")
            if event["payload"]["accountId"] != ACCOUNT_ID:
                raise ValueError("ACCOUNT_ID_MISMATCH")
            previous = event["hash"]
            rows.append(event)
        return rows

    def restore(self):
        events = self.read_events()
        if not events:
            raise FileNotFoundError("ACCOUNT_NOT_CREATED")
        p = events[-1]["payload"]
        book = NativeBook(p["startDay"], p["calendar"], p["initialCapital"], p["marks"], p["nativeState"])
        if p.get("nativeClockAt"):
            book.env.calendar_dt = book.env.trading_dt = datetime.fromisoformat(p["nativeClockAt"])
        if book.summary() != p["summary"]:
            raise ValueError("NATIVE_RESTORE_SUMMARY_MISMATCH")
        return book, p, events

    def init_or_restore(self):
        with exclusive(self.directory):
            if self.journal.exists():
                book, payload, events = self.restore()
                write_json(self.directory / "state.json", payload)
                return self.receipt(book, payload, events, False)
            created = now()
            day = created[:10]
            # Only needed to instantiate an empty native account. This is not
            # an executable trading calendar; future plans need verified dates.
            from datetime import date
            previous = (date.fromisoformat(day) - timedelta(days=1)).isoformat()
            calendar = [previous, day]
            book = NativeBook(day, calendar)
            payload = {
                "accountId": ACCOUNT_ID, "currency": "CNY", "initialCapital": 10_000_000.0,
                "createdAt": created, "performanceStartNotBefore": created,
                "purpose": "PRINCIPAL_FORWARD_PAPER_ACCOUNT", "startDay": day,
                "calendar": calendar, "calendarStatus": "BOOTSTRAP_ONLY_NOT_TRADING_AUTHORITY",
                "marks": {}, "orders": [], "trades": [], "fees": 0.0,
                "nativeState": book.state(), "summary": book.summary(),
                "executionStatus": "NO_FROZEN_PRINCIPAL_PLAN_NO_LIVE_FEED",
                "liveBrokerConnection": False,
            }
            payload["nativeStateSha256"] = digest(payload["nativeState"].encode())
            body = {"sequence": 1, "previousHash": "0" * 64, "event": "ACCOUNT_CREATED",
                    "recordedAt": created, "payload": payload}
            event = dict(body, hash=digest(body))
            with self.journal.open("xb") as f:
                f.write((canonical(event) + "\n").encode("utf-8")); f.flush(); os.fsync(f.fileno())
            write_json(self.directory / "state.json", payload)
            restored, readback, events = self.restore()
            return self.receipt(restored, readback, events, True)

    def commit_plan(self, plan_path):
        """Stage a real prospective PRINCIPAL plan; cannot import lab P&L."""
        plan_bytes = read_plan_source_bytes(plan_path)
        plan = json.loads(plan_bytes.decode("utf-8-sig"))
        with exclusive(self.directory):
            book, payload, events = self.restore()
            if plan.get("classification") != "FORWARD_PLAN" or plan.get("authorTrack") != "PRINCIPAL":
                raise ValueError("ONLY_FORWARD_PRINCIPAL_PLAN_ALLOWED")
            plan_id = plan.get("id")
            if not isinstance(plan_id, str) or not plan_id or not plan.get("text", "").strip():
                raise ValueError("PLAN_ID_AND_TEXT_REQUIRED")
            plans = payload.setdefault("plans", {})
            if plan_id in plans:
                if plans[plan_id]["fileSha256"] != digest(plan_bytes):
                    raise ValueError("IMMUTABLE_PLAN_ID_CONFLICT")
                if not plans[plan_id].get("sourceBytesArchive"):
                    plans[plan_id]["sourceBytesArchive"] = self._archive_plan_bytes(plan_bytes)
                    self._commit("PLAN_SOURCE_BYTES_ARCHIVED", payload, events)
                return plans[plan_id]
            saved = datetime.fromisoformat(plan["decisionSavedAt"])
            known = datetime.fromisoformat(plan["inputKnownAt"])
            created = datetime.fromisoformat(payload["createdAt"])
            wall = datetime.fromisoformat(now())
            if any(x.utcoffset() is None for x in (saved, known)) or not created <= saved <= wall or known > saved:
                raise ValueError("PLAN_TIME_OR_BACKFILL_DENIED")
            payload["plans"][plan_id] = dict(plan, fileSha256=digest(plan_bytes), importedAt=now(),
                                            sourcePath=str(Path(plan_path).resolve()),
                                            sourceBytesArchive=self._archive_plan_bytes(plan_bytes))
            self._commit("PLAN_FROZEN", payload, events)
            return payload["plans"][plan_id]

    def _archive_plan_bytes(self, raw):
        path = self.directory/"plan_sources"/(digest(raw)+".json")
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists():
            if path.read_bytes() != raw:
                raise ValueError("PLAN_SOURCE_ARCHIVE_CONFLICT")
        else:
            with path.open("xb") as f:
                f.write(raw);f.flush();os.fsync(f.fileno())
        return str(path.resolve())

    @staticmethod
    def expire_pending(payload, wall):
        changed=[]
        for order in payload["orders"]:
            if order["status"] != "STAGED_AWAITING_EXECUTION_EVIDENCE":
                continue
            plan=payload.get("plans",{}).get(order["planId"],{})
            scope=plan.get("decisionScopeExpiresAt")
            expired=(datetime.fromisoformat(order["expiresAt"]) <= wall or
                     datetime.fromisoformat(order["stagedAt"]).astimezone(TZ).date() < wall.astimezone(TZ).date() or
                     (scope and datetime.fromisoformat(scope) <= wall))
            if expired:
                order.update(status="EXPIRED",reservedCash=0.0,closedAt=wall.isoformat(),reason="EXPIRY_DAY_OR_PLAN_SCOPE")
                changed.append(order["id"])
        return changed

    def stage_order(self, request, *, deadline_at=None):
        """Durable order intent only. No source-less trade posting API exists."""
        from .replay import FeeModel
        from .execution_routing import generic_stage_preflight, expire_bar_intents
        with exclusive(self.directory):
            book, payload, events = self.restore()
            existing_fact = generic_stage_preflight(payload, request, digest)
            if existing_fact is not None:
                return existing_fact
            wall = datetime.fromisoformat(now())
            expired = expire_bar_intents(self,payload,wall)
            if expired:
                self._commit("ORDERS_EXPIRED",payload,events)
                events=self.read_events()
            order_id = request.get("id")
            if not isinstance(order_id, str) or not order_id:
                raise ValueError("ORDER_ID_REQUIRED")
            old = next((o for o in payload["orders"] if o["id"] == order_id), None)
            if old:
                if old["requestHash"] != digest(request):
                    raise ValueError("IMMUTABLE_ORDER_ID_CONFLICT")
                return old
            plan = payload.get("plans", {}).get(request.get("planId"))
            if not plan or request not in plan.get("orders", []):
                raise ValueError("EXACT_FROZEN_ORDER_TERMS_REQUIRED")
            if datetime.fromisoformat(plan["decisionSavedAt"]) > wall:
                raise ValueError("ORDER_STAGE_BEFORE_PLAN_SAVE_DENIED")
            if plan.get("decisionScopeExpiresAt") and datetime.fromisoformat(plan["decisionScopeExpiresAt"]) <= wall:
                raise ValueError("PLAN_SCOPE_EXPIRED")
            side, qty, price = request.get("side"), request.get("quantity"), request.get("limitPrice")
            import math
            if side not in ("BUY", "SELL") or type(qty) is not int or qty <= 0 or type(price) not in (int, float) or not math.isfinite(price) or price <= 0:
                raise ValueError("INVALID_ORDER_TERMS")
            symbol = request.get("symbol", "")
            from .market_rules import normal_limit_rule, RULE_POLICY
            board=normal_limit_rule(symbol)
            holding=book.position(symbol).quantity if side=="SELL" else 0
            if not board.valid_quantity(side,qty,holding):
                raise ValueError("NORMAL_LIMIT_ORDER_QUANTITY_INVALID_"+board.market)
            expires = datetime.fromisoformat(request["expiresAt"])
            wall = datetime.fromisoformat(now())
            if expires.utcoffset() is None or expires <= wall:
                raise ValueError("ORDER_ALREADY_EXPIRED")
            fees = FeeModel().calculate(wall.date().isoformat(), side, price, qty)
            reserve = round(price * qty + sum(fees.values()), 2) if side == "BUY" else 0.0
            pending = [o for o in payload["orders"] if o["status"] == "STAGED_AWAITING_EXECUTION_EVIDENCE"]
            if side == "BUY" and reserve + sum(o["reservedCash"] for o in pending) > book.portfolio.cash + 1e-6:
                raise ValueError("INSUFFICIENT_CASH_INCLUDING_FEES")
            if side == "SELL":
                reserved = sum(o["quantity"] for o in pending if o["side"] == "SELL" and o["symbol"] == symbol)
                if qty + reserved > book.position(symbol).closable:
                    raise ValueError("T_PLUS_1_OR_RESERVED_INVENTORY")
            # Re-sample under the same ledger lock after validation. This is
            # the intent-acceptance instant, not the caller's pre-lock clock.
            stage_wall = check_stage_time(plan, request, datetime.fromisoformat(now()), deadline_at, not_before=wall)
            order = dict(request, requestHash=digest(request), stagedAt=stage_wall.isoformat(), reservedCash=reserve,
                         status="STAGED_AWAITING_EXECUTION_EVIDENCE", authorTrack="PRINCIPAL",
                         timingGuardVersion=TIMING_GUARD,
                         rulePolicyVersion=RULE_POLICY,
                         costAssumptions=FeeModel().manifest())
            payload["orders"].append(order)
            payload["executionStatus"] = "STAGED_ORDERS_NO_SOURCELESS_FILL_ALLOWED"
            self._commit("ORDER_STAGED", payload, events)
            return order

    def cancel_order(self, order_id):
        with exclusive(self.directory):
            _,payload,events=self.restore()
            order=next((o for o in payload["orders"] if o["id"]==order_id),None)
            if not order:
                raise ValueError("ORDER_NOT_FOUND")
            if order["status"]=="STAGED_AWAITING_EXECUTION_EVIDENCE":
                order.update(status="CANCELLED",reservedCash=0.0,closedAt=now(),reason="PRINCIPAL_MANUAL_CANCEL")
                self._commit("ORDER_CANCELLED",payload,events)
            return order

    def _commit(self, kind, payload, events):
        payload["nativeStateSha256"] = digest(payload["nativeState"].encode())
        body = dict(sequence=len(events)+1, previousHash=events[-1]["hash"], event=kind, recordedAt=now(), payload=payload)
        event = dict(body, hash=digest(body))
        with self.journal.open("ab") as f:
            f.write((canonical(event)+"\n").encode("utf-8")); f.flush(); os.fsync(f.fileno())
        # A failure here is an uncertain receipt, not a rolled-back journal.
        # Retrying the same immutable id reads the committed result above.
        write_json(self.directory/"state.json", payload)

    def receipt(self, book, payload, events, created):
        return {"accountId": payload["accountId"], "createdThisCall": created,
                "createdAt": payload["createdAt"], "verifiedAt": now(),
                "journalEvents": len(events), "journalTip": events[-1]["hash"],
                "nativeStateSha256": payload["nativeStateSha256"],
                "journalSha256": digest(self.journal.read_bytes()),
                "accountPath": str(self.directory.resolve()),
                "orders": len(payload["orders"]), "trades": len(payload["trades"]), "fees": payload["fees"],
                "plans": len(payload.get("plans", {})),
                "summary": book.summary(), "executionStatus": payload["executionStatus"]}
