"""Read published financial research by US ticker or Chinese industry. No model calls."""

import argparse
import base64
import csv
import hashlib
import io
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote
from urllib.request import Request, urlopen


REPO = "yennanliu/finance_data"
API = f"https://api.github.com/repos/{REPO}"
REPORT_NAME = re.compile(r"fundamental_analysis_(\d{4}-\d{2}-\d{2})_gemini\.md")


def fetch(url):
    request = Request(url, headers={"User-Agent": "Xuntian-public-research"})
    with urlopen(request, timeout=20) as response:
        return response.read()


def blob_hash(data):
    return hashlib.sha1(b"blob " + str(len(data)).encode() + b"\0" + data).hexdigest()


def cached_blob(entry, commit, destination, *, repo=REPO):
    path = destination / (entry["sha"] + "-" + Path(entry["path"]).name)
    fetched = False
    if path.exists():
        data = path.read_bytes()
    else:
        url = f"https://raw.githubusercontent.com/{repo}/{commit}/{quote(entry['path'])}"
        data = base64.b64decode(entry["content"]) if entry.get("encoding") == "base64" else fetch(url)
        if blob_hash(data) != entry["sha"]:
            raise ValueError("GitHub content differs from the selected object")
        try:
            with path.open("xb") as stream:
                stream.write(data)
        except FileExistsError:
            data = path.read_bytes()
        fetched = True
    if blob_hash(data) != entry["sha"]:
        raise ValueError(f"Cached Git object mismatch: {path}")
    return data.decode("utf-8-sig"), {"file": str(path.resolve()), "git_blob": entry["sha"],
            "url": f"https://github.com/{repo}/blob/{commit}/{quote(entry['path'])}"}, fetched


def industry_index(industry, destination):
    repo = "manymore13/report"
    path = "eastmoney/today.md"
    api = f"https://api.github.com/repos/{repo}"
    commit = json.loads(fetch(f"{api}/commits?path={path}&per_page=1"))[0]
    destination.mkdir(parents=True, exist_ok=True)
    # Test the last commit touching this file. A change elsewhere in the repo is irrelevant.
    revision = destination / ("industry-index-" + commit["sha"] + ".json")
    if revision.exists():
        entry = json.loads(revision.read_text(encoding="utf-8"))
    else:
        entry = json.loads(fetch(f"{api}/contents/{path}?ref={commit['sha']}"))
    body, source, fetched = cached_blob(entry, commit["sha"], destination, repo=repo)
    if not revision.exists():
        try:
            with revision.open("x", encoding="utf-8") as stream:
                json.dump({"path": path, "sha": entry["sha"]}, stream)
        except FileExistsError:
            pass
    entries = re.findall(r"^\|\s*\[([^\]]+)\]\((https?://[^)]+)\)\s*\|\s*([^|]+?)\s*\|\s*([^|]+?)\s*\|", body, re.MULTILINE)
    if not entries:
        raise ValueError("Published table format changed")
    return {"provider": repo, "checked_at": datetime.now(timezone.utc).isoformat(),
            "index_commit_at": commit["commit"]["committer"]["date"], "source": source,
            "industry": industry, "total_index_rows": len(entries),
            "matches": [{"title": title, "url": url, "industry": group, "publisher": publisher}
                        for title, url, group, publisher in entries if group == industry],
            "new_raw_download": fetched, "model_calls": 0}


def download(ticker, destination):
    symbol = ticker.lower()
    if not re.fullmatch(r"[a-z0-9][a-z0-9.-]{0,18}", symbol):
        raise ValueError("Expected a ticker, e.g. ONDS or RKLB")
    destination.mkdir(parents=True, exist_ok=True)
    now = datetime.now(timezone.utc)
    head = json.loads(fetch(f"{API}/commits?per_page=1&until={quote(now.isoformat())}"))[0]
    commit = head["sha"]
    prefix = f"ai_gen_report/fundamental/{symbol}"
    entries = json.loads(fetch(f"{API}/contents/{prefix}?ref={commit}"))
    reports = []
    for entry in entries:
        match = REPORT_NAME.fullmatch(entry["name"])
        if match and match[1] <= now.date().isoformat():
            reports.append((match[1], entry))
    if not reports:
        raise ValueError(f"No dated primary Gemini report in {prefix}")
    reports.sort(key=lambda pair: pair[0])
    report_date, item = reports[-1]
    tables = json.loads(fetch(f"{API}/contents/data/fundamentals?ref={commit}"))
    financial = next((entry for entry in tables if entry["name"] == symbol + ".csv"), None)
    if financial is None:
        raise ValueError(f"No published financial CSV for {symbol}")
    article, article_file, first = cached_blob(item, commit, destination)
    table, table_file, second = cached_blob(financial, commit, destination)
    rows = [r for r in csv.DictReader(io.StringIO(table)) if r["filed"] and r["filed"] <= now.date().isoformat()]
    if not rows:
        raise ValueError("No financial rows with filing dates")
    latest = max(rows, key=lambda r: (r["period_end"], r["filed"]))
    header = article.split("---", 2)
    if len(header) != 3 or header[0].strip():
        raise ValueError("Report front matter missing")
    meta = dict(re.findall(r"^([a-z_]+):\s*([^\r\n]+)$", header[1], re.MULTILINE))
    if meta.get("ticker", "").strip('"').lower() != symbol or meta.get("date", "").strip('"') != report_date:
        raise ValueError("Report header and dated ticker path disagree")
    return {"ticker": ticker.upper(), "checked_at": datetime.now(timezone.utc).isoformat(),
            "repository_commit": commit, "commit_at": head["commit"]["committer"]["date"],
            "recent_report_dates": [day for day, _ in reports[-4:]],
            "selection": "latest standard dated Gemini report; alternate editions excluded",
            "fetched_new_source_bodies": int(first) + int(second), "model_calls": 0,
            "report": article_file, "fundamentals": table_file,
            "fiscal_csv_latest": {k: latest[k] for k in ("period_end", "filed", "form", "revenue", "operating_income")},
            "publisher_metadata": {k: meta.get(k) for k in ("provider", "price_date", "arithmetic_check",
                                  "weighted_fair_value_stated", "weighted_fair_value_recomputed")},
            "usage": "Third-party analysis for research leads. Verify period, units and filing before using a numeric claim."}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    selection = parser.add_mutually_exclusive_group(required=True)
    selection.add_argument("--ticker", help="US company symbol covered by finance_data")
    selection.add_argument("--industry", help="Exact Chinese industry label, e.g. 半导体")
    parser.add_argument("--cache", required=True, type=Path)
    args = parser.parse_args()
    result = download(args.ticker, args.cache) if args.ticker else industry_index(args.industry, args.cache)
    print(json.dumps(result, ensure_ascii=False, indent=2))
