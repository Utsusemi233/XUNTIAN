"""Consume zt-ladder's published daily JSON without running its UI or network crawlers."""
from __future__ import annotations

from datetime import datetime, timezone, timedelta
import json
from pathlib import Path
from urllib.request import Request, urlopen

TZ = timezone(timedelta(hours=8))
BASE = "https://raw.githubusercontent.com/lile-asdc/zt-ladder/main/public/data/"
ROOT = Path(__file__).resolve().parents[2] / "daily_snapshots"


def fetch_json(name):
    url = BASE + name
    requested = datetime.now(TZ).isoformat()
    with urlopen(Request(url, headers={"User-Agent": "Xuntian-research/1.0"}), timeout=30) as response:
        raw = response.read()
    observed = datetime.now(TZ).isoformat()
    return json.loads(raw.decode("utf-8-sig")), raw, {
        "source_url": url, "requested_at": requested, "observed_at": observed}


def archive(day, data, raw, metadata):
    if data.get("date") != day:
        raise ValueError("Supplier day does not match requested day")
    now = datetime.now(TZ)
    folder = ROOT / day / "zt_ladder" / now.strftime("%Y%m%dT%H%M%S%f%z")
    folder.mkdir(parents=True, exist_ok=False)
    (folder / "raw.json").write_bytes(raw)
    manifest = dict(metadata, day=day, upstream_updated_at=data.get("updatedAt"),
                    available_at=datetime.now(TZ).isoformat(),
                    source="lile-asdc/zt-ladder published daily artifact",
                    row_count=sum(len(row["stocks"]) for row in data.get("rows", [])))
    (folder / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"day": day, "path": str(folder), "row_count": manifest["row_count"],
            "sealed": data.get("stats", {}).get("sealed")}


def collect(day):
    datetime.strptime(day, "%Y-%m-%d")
    if day > datetime.now(TZ).date().isoformat():
        raise ValueError("Future signal day")
    data, raw, meta = fetch_json(day + ".json")
    return archive(day, data, raw, meta)


def read_snapshot(day, as_of):
    cutoff = datetime.fromisoformat(as_of) if isinstance(as_of, str) else as_of
    if cutoff.tzinfo is None:
        raise ValueError("as_of requires timezone")
    if day > cutoff.date().isoformat():
        return None
    for path in sorted((ROOT / day / "zt_ladder").glob("*/manifest.json"), reverse=True):
        meta = json.loads(path.read_text("utf-8"))
        clocks = [datetime.fromisoformat(meta[k]) for k in ("observed_at", "available_at")]
        if meta.get("upstream_updated_at"):
            clocks.append(datetime.fromisoformat(meta["upstream_updated_at"]))
        if any(t.tzinfo is None for t in clocks):
            continue
        if max(clocks) > cutoff:
            continue
        raw = json.loads((path.parent / "raw.json").read_text("utf-8"))
        if raw.get("date") != day:
            continue
        return {"data": raw, "available_at": max(clocks).isoformat(), "source_path": str(path)}
    return None


def context(day, as_of):
    packet = read_snapshot(day, as_of)
    if not packet:
        return {"status": "not_available_at_cutoff", "day": day}
    data = packet["data"]
    # Upstream rewrites old days, including next-day premium. Never pass the whole JSON.
    current_fields = ("sealed", "firstBoard", "sealRate")
    stock_fields = ("code", "name", "boards", "firstTime", "lastTime", "oneWord", "reason", "sector")
    sealed = [s for group in data.get("rows", []) for s in group["stocks"] if not s.get("broken")]
    return {
        "status": "available", "day": day, "available_at": packet["available_at"],
        "source_path": packet["source_path"],
        "stats": {key: data.get("stats", {}).get(key) for key in current_fields},
        "sealed_max_board": max((s["boards"] for s in sealed), default=None),
        "failed_previous_streaks": data.get("stats", {}).get("broken"),
        "failed_intraday_boards": len(data.get("zb", [])),
        "themes": data.get("themes", [])[:8],
        "promotion": data.get("promotion", []),
        "sector_heat": data.get("sectorHeat", [])[:8],
        "external_emotion": data.get("emotion"),
        "leaders": [{key: s.get(key) for key in stock_fields}
                    for s in sorted(sealed, key=lambda s: (-s["boards"], s.get("firstTime") or "99:99", s["code"]))[:8]],
        "scope": "复用项目已发布的东财/同花顺整理结果；涨停原因按分隔词聚合，非完整板块成分。failed_previous_streaks是昨日连板失败，非全部炸板；sector_heat含此类股票。外部情绪分是作者固定权重参考，不替换巡天环境格，不作为已验证交易收益信号。",
    }


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=("collect", "read"))
    parser.add_argument("--day", required=True)
    parser.add_argument("--as-of")
    args = parser.parse_args()
    result = collect(args.day) if args.command == "collect" else context(args.day, args.as_of)
    print(json.dumps(result, ensure_ascii=False))

