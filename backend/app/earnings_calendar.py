"""Bounded refresh of dated earnings releases even when the price cache is warm."""

from datetime import date, datetime
import hashlib
import math

import yfinance as yf

from app.data_services import limited
from app.market_policy import FOCUS
from app.trader_lab import ET


def value(x):
    try:
        v = float(x)
        return v if math.isfinite(v) else None
    except (ValueError, TypeError, OverflowError):
        return None


def read_calendar(frame, day, observed):
    result = {}
    if frame is None or frame.empty:
        return result
    as_of = date.fromisoformat(day)
    now = observed.astimezone(ET)
    for ts, row in frame.sort_index().iterrows():
        if ts.tzinfo is None:
            continue
        stamp = ts.tz_convert(ET)
        when = stamp.date()
        actual, estimate = (
            value(row.get("Reported EPS")),
            value(row.get("EPS Estimate")),
        )
        if when > max(now.date(), as_of) and actual is None and estimate is not None:
            if (when - now.date()).days <= 120:
                result.setdefault(
                    "next_consensus",
                    dict(
                        date=when.isoformat(),
                        mean=estimate,
                        source="YAHOO_DATES",
                        observed_at=now.isoformat(),
                    ),
                )
            continue
        if actual is None or not 0 <= (as_of - when).days <= 40 or stamp > now:
            continue
        minute = stamp.hour * 60 + stamp.minute
        phase = (
            "PRE"
            if 240 <= minute < 570
            else "POST"
            if 960 <= minute < 1260
            else "UNKNOWN"
        )
        pct = value(row.get("Surprise(%)"))
        surprise = (
            pct / 100
            if pct is not None
            else (
                (actual - estimate) / abs(estimate)
                if estimate is not None and abs(estimate) > 0.001
                else None
            )
        )
        # Yahoo's date table gives a time bucket, not necessarily the exact minute.
        result["event_info"] = dict(
            date=when.isoformat(),
            stamp=stamp.isoformat(),
            phase=phase,
            actual=actual,
            consensus=estimate,
            surprise=surprise,
            source="YAHOO_DATES",
            observed_at=now.isoformat(),
        )
        result["event"] = [when.isoformat(), surprise]
    return result


def add_sample_size(forecast, frame):
    if frame is None or "0q" not in frame.index:
        return
    row = frame.loc["0q"]
    avg = value(row.get("avg"))
    n = value(row.get("numberOfAnalysts"))
    if (
        row.get("currency") == "USD"
        and avg is not None
        and n
        and n > 0
        and n.is_integer()
        and abs(forecast["mean"] - avg) <= 0.00501
    ):
        forecast.update(mean=avg, analysts=int(n), source="YAHOO_DATES_0Q")


def refresh(accepted, day, services, *, limit=18):
    # Select at most one small rotating batch. Historical signals remain immutable.
    def priority(t):
        sec = accepted[t].security or {}
        dte = accepted[t].daily_bars[-1].get("days_to_earnings")
        urgent = dte is not None and 0 <= dte <= 7
        missing = sec.get("event") and not sec.get("event_info")
        return (
            t not in FOCUS,
            not urgent,
            not missing,
            hashlib.sha256((day + t).encode()).hexdigest(),
        )

    for t in sorted(accepted, key=priority)[:limit]:
        sec = accepted[t].security
        if not sec or not services.reserve("Yahoo"):
            continue
        try:
            ticker = yf.Ticker(t)
            frame = ticker.get_earnings_dates(limit=8)
            fresh = read_calendar(frame, day, datetime.now(ET))
            services.stats["earnings_dates"] += 1
            sec.update(fresh)
            services.record("Yahoo", bool(fresh))
        except Exception as exc:
            services.record("Yahoo", False, limited(exc))
            if limited(exc):
                break
            continue
        forecast = fresh.get("next_consensus")
        if t in FOCUS and forecast and services.reserve("Yahoo"):
            try:
                add_sample_size(forecast, ticker.earnings_estimate)
                services.record("Yahoo", "analysts" in forecast)
            except Exception as exc:
                services.record("Yahoo", False, limited(exc))
                if limited(exc):
                    break
