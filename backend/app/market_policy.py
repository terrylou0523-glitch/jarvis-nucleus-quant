"""Shared live-scan admission, queueing and reference data."""

import gzip
import json
import os
import statistics
from collections import defaultdict, deque
from datetime import date
from pathlib import Path

GROUPS = ("DUAL_DISCOVERY", "STAGE2_DISCOVERY", "VALUE_DISCOVERY")
MIN_COVERAGE = 0.9
FOCUS = ("AAPL", "NVDA", "KLAC")


def allowed_symbols(conn, day):
    row = conn.execute(
        "SELECT allow_entries,approved_json FROM session_entry_policy WHERE trade_date=?",
        (day,),
    ).fetchone()
    if row is None:
        return None
    return set(json.loads(row[1])) if row[0] else set()


def fair_queue(candidates, waiting):
    buckets = defaultdict(lambda: defaultdict(list))
    for item in candidates:
        group = item.get("tag", "VALUE_DISCOVERY")
        buckets[group][item.get("sector") or "Unknown"].append(item["ticker"])
    queues = []
    for sectors in buckets.values():
        lines = [
            deque(sorted(names, key=lambda t: (-waiting.get(t, 0), t)))
            for names in sectors.values()
        ]
        q = deque()
        while lines:
            lines.sort(key=lambda line: (-waiting.get(line[0], 0), line[0]))
            q.extend(line.popleft() for line in lines)
            lines = [line for line in lines if line]
        queues.append(q)
    while any(queues):
        for q in queues:
            if q:
                yield q.popleft()


def coverage(audit):
    result = {}
    for group in GROUPS:
        members = [
            audit["decisions"][r["ticker"]]
            for r in audit["discovered_candidates"]
            if r["tag"] == group
        ]
        n = len(members)
        complete = sum(r.get("deep_status") == "SCORED" for r in members)
        result[group] = {
            "count": n,
            "scored": complete,
            "fraction": complete / n if n else None,
            "max_wait": max((r.get("wait_runs", 0) for r in members), default=0),
        }
    return result


def history_dir():
    pending = os.getenv("SCAN_PENDING_PATH")
    return Path(pending).parent if pending else None


def waiting_counts():
    root = history_dir()
    if not root:
        return {}
    if (root / "wait-runs.json").exists():
        return json.loads((root / "wait-runs.json").read_text())
    if (root / "pending.json").exists():
        return {t: 1 for t in json.loads((root / "pending.json").read_text())}
    return {}


def peer_group(security):
    name = security["ticker"]
    if name in {"NVDA", "KLAC", "AMD", "AVGO", "TSM", "ASML", "INTC"}:
        return "Semiconductors"
    if name == "AAPL":
        return "Consumer Electronics"
    industry = security.get("gics_industry") or ""
    if "Semiconductor" in industry:
        return "Semiconductors"
    if "Software" in industry:
        return "Software"
    return industry or security.get("gics_sector") or "Unknown"


def reference_for_day(day, history):
    """Use completed prior sessions only. Freeze membership and multiples on first use."""
    path = history / "references" / (day + ".json")
    if path.exists():
        return json.loads(path.read_text())
    by_ticker = {}
    for archive in sorted((history / "scans").glob("*.json.gz"), reverse=True):
        with gzip.open(archive, "rt") as f:
            snap = json.load(f)
        age = (date.fromisoformat(day) - date.fromisoformat(snap["date"])).days
        if age > 30:
            break
        if age <= 0:
            continue
        for t, row in snap["scores"].items():
            if t in by_ticker or row.get("quote_hold") or row.get("financial_hold"):
                continue
            group = row.get("peer_group") or peer_group(
                {"ticker": t, "gics_sector": row["sector"]}
            )
            if row["sector"] == "Information Technology" and group == row["sector"]:
                continue
            metric = row.get("ev_ebit")
            if row["sector"] == "Real Estate" and row.get("routed_name") == "P/FFO":
                metric = row.get("routed_val")
            if metric and metric > 0:
                by_ticker[t] = (group, metric)
    grouped = defaultdict(list)
    for t, (group, x) in by_ticker.items():
        grouped[group].append(x)
    return {
        "date": day,
        "members": by_ticker,
        "groups": {
            k: {
                "count": len(v),
                "median": statistics.median(v) if len(v) >= 5 else None,
            }
            for k, v in grouped.items()
        },
    }


def reusable_statements(day, filings):
    root = history_dir()
    if not root:
        return {}
    verified = {
        t: max((r[0] for r in item["reports"] if r[1] <= day), default=None)
        for t, item in filings.items()
        if item["checked"] == day
    }
    previous = {}
    for path in sorted((root / "scans").glob("*.json.gz"), reverse=True)[:10]:
        with gzip.open(path, "rt") as f:
            saved = json.load(f)
        if not saved["date"] < day:
            continue
        for t, statements in saved.get("financials", {}).items():
            if t in previous or not verified.get(t) or not statements:
                continue
            current = [
                s
                for s in statements
                if s.get("filing_date") and s["available_date"] <= day
            ]
            if not current or max(s["period_end_date"] for s in current) != verified[t]:
                continue
            if not any(
                s["period_type"] == "TTM" and s["period_end_date"] == verified[t]
                for s in current
            ):
                continue
            if any(r[1] > saved["date"] for r in filings[t]["reports"]):
                continue
            previous[t] = [{k: v for k, v in s.items() if k != "id"} for s in current]
    return previous


def historical_multiples(frame, annual):
    """Pair each reported FY with the first available close at or after disclosure."""
    multiples, yields = [], []
    for stmt in annual[:5]:
        if not stmt.get("filing_date"):
            continue
        samples = frame.loc[stmt["available_date"] :].head(1)
        if (
            samples.empty
            or (
                samples.index[0].date() - date.fromisoformat(stmt["available_date"])
            ).days
            > 7
        ):
            continue
        market = samples.iloc[0]["market_cap"]
        if not market or not market > 0:
            continue
        ev = market + (stmt.get("total_debt") or 0) - (stmt.get("cash_and_equiv") or 0)
        if ev <= 0:
            continue
        if (stmt.get("ebit") or 0) > 0:
            multiples.append(ev / stmt["ebit"])
        flow = (
            (stmt.get("cfo") or 0)
            - (stmt.get("capex") or 0)
            - (stmt.get("stock_based_comp") or 0)
        )
        if flow > 0:
            yields.append(flow / market)
    return multiples, yields
