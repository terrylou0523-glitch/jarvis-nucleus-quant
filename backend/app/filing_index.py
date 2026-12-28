"""Issuer-level filing dates. Never infer publication from a statement's period end."""

import gzip
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from functools import lru_cache
from pathlib import Path

from app.edgar_daily import confirm_unchanged
from app.filing_snapshot import EVENTS, merge_snapshot
from app.market_policy import history_dir
from app.public_sources import download

_lock = threading.Lock()
_next_request = 0.0


def pace():
    global _next_request
    with _lock:
        time.sleep(max(0, _next_request - time.monotonic()))
        _next_request = time.monotonic() + 0.22


def filing_dates(cik, ticker=None, stop=None, events=None):
    pace()
    if stop and stop.is_set():
        return []
    try:
        payload = json.loads(
            download(
                f"https://data.sec.gov/submissions/CIK{int(cik):010d}.json", 6000000
            )
        )
        if int(payload["cik"]) != int(cik) or (ticker and ticker not in payload.get("tickers", [])):
            return []
        rows = payload["filings"]["recent"]
        if events is not None:
            events.extend(
                [day, form, accession]
                for day, form, accession in zip(rows["filingDate"], rows["form"],
                                                rows["accessionNumber"], strict=True)
                if day and form in EVENTS
            )
        return [
            [end, day, form]
            for end, day, form in zip(
                rows["reportDate"], rows["filingDate"], rows["form"]
            )
            if form in {"10-Q", "10-K", "20-F", "40-F"} and end and day
        ][:25]
    except (OSError, ValueError, KeyError, TypeError) as exc:
        if stop and getattr(exc, "code", None) == 429:
            stop.set()
        return []


def refresh_index(tickers, ciks, day):
    root = history_dir()
    path = root / "filing-dates.json" if root else None
    data = json.loads(path.read_text()) if path and path.exists() else {}
    if day >= "2026-12-11":
        with gzip.open(
            Path(__file__).parent / "reference/filing-dates-20261211.json.gz", "rt"
        ) as stream:
            for symbol, record in json.load(stream).items():
                if symbol not in data:
                    data[symbol] = record
    data = {
        t: item
        for t, item in data.items()
        if t not in ciks or str(item["cik"]).lstrip("0") == str(ciks[t]).lstrip("0")
    }
    merge_snapshot(data, tickers, ciks, day)
    todo = [
        t
        for t in dict.fromkeys(tickers)
        if (t in ciks or t in data) and data.get(t, {}).get("checked") != day
    ]

    stop = threading.Event()

    def paced_get(url, limit):
        pace()
        return download(url, limit)

    if root and todo:
        try:
            confirm_unchanged(root, day, todo, data, ciks, paced_get)
        except (OSError, ValueError, KeyError, IndexError, TypeError) as exc:
            if getattr(exc, "code", None) == 429:
                stop.set()
        todo = [t for t in todo if data.get(t, {}).get("checked") != day]

    def update(t):
        if stop.is_set():
            return False
        cik = ciks.get(t) or data[t]["cik"]
        events = []
        entries = [
            record
            for record in filing_dates(cik, None if t in ciks else t, stop, events)
            if record[0] <= record[1] <= day
        ]
        if entries:
            recent = [e for e in events if e[0] <= day][:16]
            data[t] = {
                "checked": day,
                "cik": cik,
                "reports": entries,
                "events": [e[:2] for e in recent],
                "event_accessions": [e[2] if len(e) == 3 else None for e in recent],
            }
        return bool(entries)

    # Avoid repeated requests if the SEC endpoint is unavailable on the runner.
    probes = [update(t) for t in todo[:4]]
    if any(probes):
        with ThreadPoolExecutor(max_workers=4) as pool:
            for start in range(4, len(todo), 24):
                successes = list(pool.map(update, todo[start : start + 24]))
                if stop.is_set() or not any(successes):
                    break
    if path and data:
        root.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, separators=(",", ":")))
    return data


def match_filing(row, reports, day):
    if not row.get("period_end_date"):
        return None
    end = date.fromisoformat(row["period_end_date"])
    return min(
        (
            filed
            for period, filed, form in reports
            if filed <= day
            and (row["period_type"] == "TTM" or form != "10-Q")
            and abs((end - date.fromisoformat(period)).days) <= 7
        ),
        default=None,
    )


def reconcile_dates(result, reference, day):
    reports = [r for r in reference.get("reports", []) if r[1] <= day]
    for row in result.financials_pit:
        filed = match_filing(row, reports, day)
        if filed:
            row["filing_date"] = row["available_date"] = filed
    return max((r[0] for r in reports), default=None)


def restore_annual_rows(result, available):
    existing = {
        s["period_end_date"]
        for s in result.financials_pit
        if s.get("period_type") == "FY"
    }
    recovered = []
    for filed, (stmt, archive) in sorted(available.items(), reverse=True)[:5]:
        if any(
            abs(
                (
                    date.fromisoformat(end)
                    - date.fromisoformat(stmt["period_end_date"])
                ).days
            )
            <= 7
            for end in existing
        ):
            continue
        result.financials_pit.append(dict(stmt))
        existing.add(stmt["period_end_date"])
        recovered.append(
            dict(period=stmt["period_end_date"], filed=filed, archive=archive)
        )
    return recovered


@lru_cache(maxsize=1)
def share_evidence():
    return json.loads((Path(__file__).parent / "reference/sec-shares.json").read_text())


def restated_shares(stmt, frame):
    """Check both the SEC date and the split basis against the provider's FY shares."""
    info = share_evidence().get(stmt.get("ticker"))
    if not info or frame.empty:
        return None
    as_of = frame.index[-1].date().isoformat()
    latest = frame.iloc[-1]
    if not latest.get("market_cap") or not latest.get("close_price"):
        return None
    current = latest["market_cap"] / latest["close_price"]
    for row in info["shares"]:
        if (
            row["filed"] > as_of
            or abs(
                (
                    date.fromisoformat(row["end"])
                    - date.fromisoformat(stmt["period_end_date"])
                ).days
            )
            > 7
        ):
            continue
        if abs((stmt.get("shares_diluted") or 0) / row["val"] - 1) > 0.02:
            continue
        if not 0.5 < current / row["val"] < 2:
            continue
        return dict(row, source=info["url"])
    return None


def supplement_filing(result, day):
    """Use a dated SEC XBRL supplement when upstream TTM lags the filing."""
    from pathlib import Path

    if result.ticker != "NVDA" or not all(
        r.get("period_end_date") for r in result.financials_pit
    ):
        return
    raw = json.loads(
        (Path(__file__).parent / "static/research/NVDA-20261025.json").read_text()
    )
    end = raw["period_end"]
    if raw["filing_date"] > day or any(
        r["period_end_date"] >= end for r in result.financials_pit
    ):
        return
    row = {k: fy + current - prior for k, (fy, current, prior) in raw["flows"].items()}
    bal = raw["balance"]
    row["ebitda"] = row["ebit"] + row["depreciation_amort"]
    row["tangible_book_value"] = (
        bal["shareholders_equity"] - bal.pop("intangibles") - bal.pop("goodwill")
    )
    bal["cash_and_equiv"] += bal.pop("marketable")
    row.update(bal)
    row.update(
        ticker=result.ticker,
        period_type="TTM",
        period_end_date=end,
        available_date=raw["filing_date"],
        filing_date=raw["filing_date"],
        total_debt=bal["short_term_debt"] + bal["long_term_debt"],
    )
    result.financials_pit.insert(0, row)
