"""Read-only daily research data, explicit calendars and point-in-time snapshots.

Prices remain in their stated basis.  This module never fills a missing price or
infers executable CNY quotes from a Qlib research price.
"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
import hashlib
import json
import math
from pathlib import Path
import re
import struct


CN_TIMEZONE = timezone(timedelta(hours=8))


def timestamp(value: str) -> datetime:
    """Parse an ISO timestamp; timezone-naive input is a contract error."""
    if not isinstance(value, str):
        raise ValueError("timestamp must be a timezone-aware ISO string")
    result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if result.tzinfo is None or result.utcoffset() is None:
        raise ValueError("timestamp must include timezone")
    return result


def validate_calendar(calendar: list[str]) -> list[str]:
    """Validate the caller's complete, strictly increasing planned sessions."""
    days = list(calendar)
    if not days or any(date.fromisoformat(d).isoformat() != d for d in days):
        raise ValueError("calendar must contain ISO session dates")
    if days != sorted(set(days)):
        raise ValueError("calendar must be strictly increasing without duplicates")
    return days


def session_at(session: str, which: str = "close") -> datetime:
    """A-share planned session boundary; calendar supplies holidays explicitly."""
    if which not in {"open", "close"}:
        raise ValueError("which must be open or close")
    clock = time(9, 30) if which == "open" else time(15)
    return datetime.combine(date.fromisoformat(session), clock, CN_TIMEZONE)


def next_planned_session(calendar: list[str], ready_at: str) -> str | None:
    ready = timestamp(ready_at)
    return next((d for d in validate_calendar(calendar) if session_at(d, "open") > ready), None)


def finite_price(value) -> bool:
    return (isinstance(value, (int, float)) and not isinstance(value, bool)
            and math.isfinite(value) and value > 0)


def price_problem(row: dict | None, field: str = "close") -> str | None:
    """Explain unusable research observations without converting unknown to zero."""
    if row is None:
        return "missing_row"
    if row.get("stale") or row.get("observed_session", row["session"]) != row["session"]:
        return "stale_observation"
    if row.get("observed") is not True:
        return row.get("missing_reason") or "not_observed"
    if row.get("tradable") is False:
        return "not_tradable"
    if row.get("volume") == 0:
        return "no_trade"
    if row.get("quality_issues"):
        return "invalid_observation"
    value = row.get(field)
    if value == 0:
        return "zero_price"
    if not finite_price(value):
        return "missing_or_invalid_price"
    return None


def index_rows(rows: list[dict], calendar: list[str]) -> dict:
    sessions = set(validate_calendar(calendar))
    indexed = {}
    for row in rows:
        key = (row["symbol"], row["session"])
        if key[1] not in sessions:
            raise ValueError(f"row session outside explicit calendar: {key}")
        if key in indexed:
            raise ValueError(f"duplicate market row: {key}")
        if row.get("price_basis") not in {"adjusted_research", "raw_cny"}:
            raise ValueError(f"unknown price basis: {key}")
        if row.get("available_at") is not None:
            timestamp(row["available_at"])
        indexed[key] = row
    return indexed


def build_snapshot(rows: list[dict], calendar: list[str], *, session: str,
                   cutoff: str, universe: list[str], snapshot_id: str | None = None,
                   availability_mode: str = "system_acquired",
                   universe_metadata: dict | None = None,
                   risk_budget: dict | None = None,
                   source_metadata: dict | None = None) -> dict:
    """Freeze visible daily history for an explicit candidate universe.

    Unknown acquisition times are excluded. Public reconstructions must supply
    public availability times themselves; switching the mode invents no dates.
    Universe membership is a caller input and its provenance stays visible.
    """
    days = validate_calendar(calendar)
    cut = timestamp(cutoff)
    if session not in days or session_at(session) > cut:
        raise ValueError("snapshot session must have closed by cutoff")
    if availability_mode not in {"system_acquired", "public_reconstruction"}:
        raise ValueError("unknown availability_mode")
    if len(universe) != len(set(universe)):
        raise ValueError("universe contains duplicates")
    indexed = index_rows(rows, days)
    history, exclusions = [], []
    for symbol in universe:
        for day in days[:days.index(session) + 1]:
            original = indexed.get((symbol, day))
            reason = "missing_row"
            if original is not None:
                at = original.get("available_at")
                reason = ("unknown_availability" if at is None else
                          "after_cutoff" if timestamp(at) > cut else None)
            if reason is None:
                history.append(dict(original))
            else:
                # Do not expose future/unknown prices inside a cutoff snapshot.
                history.append({"symbol": symbol, "session": day, "open": None,
                                "close": None, "observed": False, "tradable": None,
                                "price_basis": original["price_basis"] if original else "adjusted_research",
                                "available_at": None, "missing_reason": reason})
                exclusions.append({"symbol": symbol, "session": day, "reason": reason})
    latest = {r["symbol"]: r for r in history if r["session"] == session}
    eligibility = []
    for symbol in universe:
        row = latest[symbol]
        problem = price_problem(row)
        eligibility.append({"symbol": symbol, "research_eligible": problem is None,
                            "reason": problem,
                            "execution_eligible": (problem is None and row.get("tradable") is True
                                                   and row["price_basis"] == "raw_cny")})
    result = {"session": session, "cutoff": cutoff, "availability_mode": availability_mode,
              "calendar": days, "universe": list(universe), "rows": history,
              "eligibility": eligibility, "exclusions": exclusions,
              "universe_metadata": universe_metadata or {"status": "caller_supplied_unverified"},
              "risk_budget": risk_budget or {"status": "research_only_no_orders"},
              "source_metadata": source_metadata or {}}
    encoded = json.dumps(result, sort_keys=True, ensure_ascii=False, allow_nan=False).encode("utf-8")
    result = json.loads(encoded)  # detach nested caller data from the frozen input
    result["id"] = snapshot_id or "market-" + hashlib.sha256(encoded).hexdigest()[:20]
    return result


def _read_bin(path: Path, calendar_size: int) -> dict[int, float | None]:
    if not path.exists():
        return {}
    raw = path.read_bytes()
    if len(raw) < 4 or len(raw) % 4:
        raise ValueError(f"malformed Qlib feature: {path}")
    values = struct.unpack(f"<{len(raw) // 4}f", raw)
    start = values[0]
    if not math.isfinite(start) or start != int(start) or start < 0:
        raise ValueError(f"invalid Qlib calendar index: {path}")
    start = int(start)
    if start + len(values) - 1 > calendar_size:
        raise ValueError(f"Qlib feature exceeds observed calendar: {path}")
    return {start + i: float(v) if math.isfinite(v) else None for i, v in enumerate(values[1:])}


def load_qlib_daily(provider: str | Path, symbols: list[str], *, start: str | None = None,
                    end: str | None = None, available_at: str | None = None,
                    source_metadata: dict | None = None) -> dict:
    """Read existing Qlib .day.bin files, without importing Qlib or running it.

    The float32 header indexes calendars/day.txt, never the future calendar.
    All history in this package inherits its actual package availability. None
    means unknown. Source OHLC and volume checks retain invalid rows as missing.
    Tradability remains unknown unless no trade/invalid data establishes False.
    """
    root = Path(provider)
    days = validate_calendar((root / "calendars/day.txt").read_text(encoding="utf-8-sig").splitlines())
    if available_at is not None:
        timestamp(available_at)
    selected = [(i, d) for i, d in enumerate(days) if (start is None or d >= start) and (end is None or d <= end)]
    rows = []
    for symbol in symbols:
        if not re.fullmatch(r"[A-Za-z]{2}\d{6}", symbol):
            raise ValueError("Qlib symbol must be an exchange prefix plus six digits")
        fields = {field: _read_bin(root / "features" / symbol.lower() / f"{field}.day.bin", len(days))
                  for field in ("open", "high", "low", "close", "volume")}
        for i, day in selected:
            values = {k: v.get(i) for k, v in fields.items()}
            issues = []
            ohlc = [values[k] for k in ("open", "high", "low", "close")]
            complete = all(finite_price(v) for v in ohlc)
            if complete and not (values["low"] <= min(values["open"], values["close"])
                                 <= max(values["open"], values["close"]) <= values["high"]):
                issues.append("invalid_ohlc_bounds")
            if values["volume"] is not None and values["volume"] < 0:
                issues.append("negative_volume")
            rows.append({"symbol": symbol.upper(), "session": day, **values,
                         "observed": complete and not issues, "tradable":
                         False if issues or values["volume"] == 0 else None,
                         "price_basis": "adjusted_research", "available_at": available_at,
                         "stale": False, "quality_issues": issues,
                         "missing_reason": "incomplete_ohlc" if not complete else None})
    return {"calendar": days, "rows": rows,
            "metadata": {"provider": str(root.resolve()), "source": source_metadata or {},
                         "available_at": available_at, "price_basis": "adjusted_research",
                         "tradability": "unknown_without_market_rules",
                         "row_count": len(rows), "selected_start": selected[0][1] if selected else None,
                         "selected_end": selected[-1][1] if selected else None}}
