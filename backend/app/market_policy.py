"""Shared live-scan admission, queueing and reference data."""

import gzip
import json
import math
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


def fair_queue(candidates, waiting, cached=(), pending=()):
    """Allocate requests by the share of each group already covered this session.

    Previously completed inputs require no requests. Pending financials count
    neither as a completed score nor as an immediate retry at the head of the queue.
    """
    cached, pending = set(cached), set(pending)
    sizes = defaultdict(int)
    progress = defaultdict(int)
    buckets = defaultdict(lambda: defaultdict(list))
    for item in candidates:
        group = item.get("tag", "VALUE_DISCOVERY")
        t = item["ticker"]
        sizes[group] += 1
        if t in cached:
            progress[group] += int(t not in pending)
        else:
            buckets[group][item.get("sector") or "Unknown"].append(t)
    queues = {}
    for group, sectors in buckets.items():
        # Longest wait takes precedence over sector rotation. Using only the
        # symbol alphabet to break ties would repeatedly favor the same names.
        lines = [
            deque(sorted(names, key=lambda t: (-waiting.get(t, 0), t)))
            for names in sectors.values()
        ]
        q = deque()
        while lines:
            oldest = max(waiting.get(line[0], 0) for line in lines)
            for line in sorted(lines, key=lambda line: line[0]):
                if waiting.get(line[0], 0) == oldest:
                    q.append(line.popleft())
            lines = [line for line in lines if line]
        queues[group] = q
    # Reserve every sixth slot for a rotating group so a small deficit
    # elsewhere is not starved while the largest group catches up.
    order = deque(sorted(queues))
    slots = 0
    while queues:
        slots += 1
        if slots % 6:
            group = min(queues, key=lambda k: ((progress[k] + 0.5) / sizes[k], k))
        else:
            while order[0] not in queues:
                order.popleft()
            group = order[0]
            order.rotate(-1)
        yield queues[group].popleft()
        progress[group] += 1
        if not queues[group]:
            del queues[group]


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
        companies = [r for r in members if r.get("model") != "NPORT"]
        scored = sum(r.get("deep_status") == "SCORED" for r in companies)
        result[group] = {
            "companies": len(companies),
            "company_scored": scored,
            "company_fraction": scored / len(companies) if companies else None,
            "funds_scored": complete - scored,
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
    industry = " ".join((security.get("gics_industry") or "").split())
    if "semiconductor" in industry.lower():
        return "Semiconductors"
    if "software" in industry.lower():
        return "Software"
    return industry or security.get("gics_sector") or "Unknown"


def peer_sample(reference, security):
    """Match only historical observations of the same business and metric."""
    group = peer_group(security)
    key = "REIT:" + group if security.get("gics_sector") == "Real Estate" else group
    values = [
        v for name, (bucket, v) in reference.get("members", {}).items()
        if name != security["ticker"] and group not in ("Unknown", "N/A", "Other")
        and key == bucket and v is not None and math.isfinite(v) and v > 0
    ]
    return dict(count=len(values), median=statistics.median(values) if len(values) >= 5 else None)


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
        audit = snap.get("audit", {})
        if audit.get("session_confirmed") is False or audit.get("quote_recovery"):
            continue
        if age <= 0:
            continue
        for t, row in snap["scores"].items():
            if (
                t in by_ticker
                or row.get("quote_hold")
                or row.get("financial_hold")
                or row.get("supplement")
            ):
                continue
            group = peer_group({"ticker": t, "gics_sector": row["sector"],
                                "gics_industry": row.get("peer_group")})
            if row["sector"] == "Information Technology" and group == row["sector"]:
                continue
            metric = row.get("ev_ebit")
            if row["sector"] == "Real Estate" and row.get("routed_name") == "P/FFO":
                group = "REIT:" + group
                metric = row.get("routed_val")
            if metric and math.isfinite(metric) and metric > 0:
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


def reusable_statements(day, filings, annual_repairs=None):
    """Recover traceable missing FY rows independently of TTM reuse."""
    from app.filing_index import match_filing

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
        if saved["date"] > day:
            continue
        for t, statements in saved.get("financials", {}).items():
            if t in saved.get("audit", {}).get("supplements", {}):
                continue
            if not verified.get(t) or not statements:
                continue
            current = []
            for raw in statements:
                stmt = {k: v for k, v in raw.items() if k != "id"}
                filed = match_filing(stmt, filings[t]["reports"], day)
                if filed:
                    stmt["filing_date"] = stmt["available_date"] = filed
                    if (
                        annual_repairs is not None
                        and stmt["period_type"] == "FY"
                        and filed <= saved["date"]
                    ):
                        annual_repairs.setdefault(t, {}).setdefault(
                            filed, (stmt, path.name)
                        )
                if stmt.get("filing_date") and stmt["available_date"] <= day:
                    current.append(stmt)
            if t in previous or saved["date"] >= day:
                continue
            if not current:
                continue
            latest = max(s["period_end_date"] for s in current)
            if (
                abs((date.fromisoformat(latest) - date.fromisoformat(verified[t])).days)
                > 7
            ):
                continue
            if not any(
                s["period_type"] == "TTM"
                and s["period_end_date"] == latest
                and match_filing(s, filings[t]["reports"], day)
                for s in current
            ):
                continue
            if any(r[1] > saved["date"] for r in filings[t]["reports"]):
                continue
            if any(saved["date"] < filed <= day for filed, _ in filings[t].get("events", [])):
                continue
            previous[t] = [{k: v for k, v in s.items() if k != "id"} for s in current]
    return previous


def historical_multiples(frame, annual, share_records=None):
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
        if not market or not math.isfinite(market) or not market > 0:
            # Only use explicitly restated share counts on the split-adjusted
            # basis. Never infer a split ratio from an extreme price move.
            from app.filing_index import restated_shares

            match = restated_shares(stmt, frame)
            if not match:
                continue
            market = match["val"] * samples.iloc[0]["close_price"]
            if not math.isfinite(market) or market <= 0:
                continue
            if share_records is not None:
                share_records.append(match)
        ev = market + (stmt.get("total_debt") or 0) - (stmt.get("cash_and_equiv") or 0)
        if not math.isfinite(ev) or ev <= 0:
            continue
        if (stmt.get("ebit") or 0) > 0:
            multiple = ev / stmt["ebit"]
            if math.isfinite(multiple) and multiple > 0:
                multiples.append(multiple)
        flow = (
            (stmt.get("cfo") or 0)
            - (stmt.get("capex") or 0)
            - (stmt.get("stock_based_comp") or 0)
        )
        if flow > 0 and math.isfinite(flow / market):
            yields.append(flow / market)
    return multiples, yields
