"""Recover only a completed same-day quote panel. Reapply all selection rules."""

from datetime import datetime, timedelta
import gzip
import json
from zoneinfo import ZoneInfo

from app.market_policy import history_dir

ET = ZoneInfo("America/New_York")

FIELDS = {
    "price": "regularMarketPrice",
    "quote_time": "regularMarketTime",
    "market_cap": "marketCap",
    "volume_3m": "averageDailyVolume3Month",
    "sma50": "fiftyDayAverage",
    "sma200": "twoHundredDayAverage",
    "low52": "fiftyTwoWeekLow",
    "high52": "fiftyTwoWeekHigh",
    "pe": "trailingPE",
    "eps": "epsTrailingTwelveMonths",
    "open": "regularMarketOpen",
    "low": "regularMarketDayLow",
    "currency": "currency",
    "prev_close": "regularMarketPreviousClose",
    "change_pct": "regularMarketChangePercent",
    "year_pct": "fiftyTwoWeekChangePercent",
}


def recover_quotes(roster, now):
    root = history_dir()
    local = now.astimezone(ET)
    if not root or 570 <= local.hour * 60 + local.minute < 960 or not roster:
        return None
    closed = local.date()
    if local.hour < 16:
        closed -= timedelta(days=1)
        while closed.weekday() >= 5:
            closed -= timedelta(days=1)
    day = closed.isoformat()
    for archive in sorted((root / "scans").glob("*.json.gz"), reverse=True)[:12]:
        with gzip.open(archive, "rt") as stream:
            panel = json.load(stream)
        audit = panel["audit"]
        if (
            panel["date"] != day
            or audit.get("quote_reference_session") != day
            or not audit.get("session_confirmed")
            or audit.get("quote_recovery")
        ):
            continue
        # A partial page, a subset and a list of winners are never an eligible panel.
        records = audit.get("decisions", {})
        if not records or len(records) != audit.get("total_exchange_equities"):
            continue
        if len(roster.keys() & records.keys()) < 0.95 * len(roster):
            continue
        previous = {r["ticker"]: r for r in audit.get("discovered_candidates", [])}
        quotes = {}
        for ticker, item in records.items():
            if ticker not in roster and item.get("in_directory"):
                continue
            quote = {dest: item.get(src) for src, dest in FIELDS.items()}
            quote["symbol"] = ticker
            info = previous.get(ticker, {})
            quote["shortName"] = roster.get(ticker, {}).get("name") or info.get(
                "company_name"
            )
            quote["sector"] = info.get("sector")
            quote["exchange"] = info.get("exchange")
            when = quote["regularMarketTime"]
            if when and datetime.fromtimestamp(when, ET).date().isoformat() == day:
                if (
                    quote["regularMarketChangePercent"] is None
                    and quote["regularMarketPreviousClose"]
                    and quote["regularMarketPrice"]
                ):
                    quote["regularMarketChangePercent"] = 100 * (
                        quote["regularMarketPrice"]
                        / quote["regularMarketPreviousClose"]
                        - 1
                    )
                if quote["fiftyTwoWeekChangePercent"] is None:
                    quote["fiftyTwoWeekChangePercent"] = info.get("chg_52w_pct")
            elif when:
                # Retain the timestamp to distinguish stale quotes from absent ones.
                if datetime.fromtimestamp(when, ET).date().isoformat() > day:
                    continue
            quotes[ticker] = quote
        return quotes, dict(
            day=day,
            archive="history/scans/" + archive.name,
            observed_at=panel["captured_at"],
        )
    return None
