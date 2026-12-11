"""Issuer-level filing dates. Never infer publication from a statement's period end."""

import gzip
from pathlib import Path
import json
import time
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from app.public_sources import download
from app.market_policy import history_dir

_lock = threading.Lock()
_next_request = 0.0


def filing_dates(cik):
    global _next_request
    with _lock:
        time.sleep(max(0, _next_request - time.monotonic()))
        _next_request = time.monotonic() + 0.22
    try:
        rows = json.loads(
            download(
                f"https://data.sec.gov/submissions/CIK{int(cik):010d}.json", 6000000
            )
        )["filings"]["recent"]
        return [
            [end, day, form]
            for end, day, form in zip(
                rows["reportDate"], rows["filingDate"], rows["form"]
            )
            if form in {"10-Q", "10-K", "20-F", "40-F"} and end and day
        ][:25]
    except (OSError, ValueError, KeyError, TypeError):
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
    todo = [
        t
        for t in sorted(tickers)
        if t in ciks and data.get(t, {}).get("checked") != day
    ]

    def update(t):
        entries = filing_dates(ciks[t])
        if entries:
            data[t] = dict(checked=day, cik=ciks[t], reports=entries)
        return bool(entries)

    # Avoid repeated requests if the SEC endpoint is unavailable on the runner.
    if any([update(t) for t in todo[:4]]):
        with ThreadPoolExecutor(max_workers=4) as pool:
            for _ in pool.map(update, todo[4:]):
                pass
    if path and data:
        root.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, separators=(",", ":")))
    return data


def reconcile_dates(result, reference, day):
    reports = [r for r in reference.get("reports", []) if r[1] <= day]
    for row in result.financials_pit:
        if not row.get("period_end_date"):
            continue
        end = date.fromisoformat(row["period_end_date"])
        matching = [
            filing
            for period, filing, form in reports
            if (row["period_type"] == "TTM" or form != "10-Q")
            and abs((end - date.fromisoformat(period)).days) <= 7
        ]
        if matching:
            row["filing_date"] = row["available_date"] = min(matching)
    return max((r[0] for r in reports), default=None)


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
