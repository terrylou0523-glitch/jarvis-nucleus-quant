"""Read-only drawdown research attached to a completed close.

Consume the existing P10 market panel, without a quote request, personal
positions or an order. A failure cannot change any portfolio or ranking.
"""

from __future__ import annotations

import logging
import math
from datetime import date
from statistics import stdev

from app.p10_market import positive, read_cache
from app.reversal import observe

VERSION = "risk-v16"


def volatility_cap(nav):
    """A diagnostic multiplier only. Do not use the warm-up assumption live."""
    if len(nav) < 22 or not all(positive(v) for v in nav[-22:]):
        return None
    r = [b / a - 1 for a, b in zip(nav[-22:-1], nav[-21:])]
    sigma = stdev(r) * math.sqrt(252)
    if not math.isfinite(sigma):
        return None
    return {
        "sigma": round(sigma, 8),
        "multiplier": round(max(0.25, min(1.0, 0.20 / sigma)) if sigma else 1.0, 8),
    }


def diagnostic(root, days, signal, book):
    day = days[-1]
    nav = []
    for d in reversed(days[-22:]):
        if d == day:
            b = book
        else:
            record = read_cache(root / (d + ".json.gz"))
            if record.get("version") != signal.get("version") or record.get("day") != d:
                break
            b = record.get("book") or {}
        if b.get("day") != d or not b.get("fills"):
            break
        total = b["cash"] + math.fsum(b["positions"].values())
        if not positive(total):
            break
        nav.append(total)
    nxt = signal["next_session"]
    review = (
        day[:7] != nxt[:7]
        or date.fromisoformat(day).isocalendar()[:2]
        != date.fromisoformat(nxt).isocalendar()[:2]
    )
    mode = (book.get("pending") or {}).get("bull", book.get("bull"))
    out = {
        "sessions": max(0, len(nav) - 1),
        "review": review,
        "bull": mode,
        "next": nxt,
    }
    cap = volatility_cap(nav[::-1])
    if cap:
        out["sigma"] = cap["sigma"]
        if mode is True and review and signal.get("ready"):
            out["multiplier"] = cap["multiplier"]
    return out


def snapshot(root, days, signal, book, series, checks, spy):
    """Filter conflicting closing prices. Never backfill with stale snapshots."""

    def levels(t, col):
        return {
            d: v[col]
            for d, v in series.get(t, {}).items()
            if isinstance(v, (tuple, list)) and len(v) > col and positive(v[col])
        }

    day = days[-1]
    result = {
        "version": VERSION,
        "day": day,
        "index": observe(levels("^GSPC", 0), days),
        "spy": observe(spy, days),
        "shadow": diagnostic(root, days, signal, book),
        "stocks": {},
        "checked": len(checks),
        "usable": 0,
        "new": [],
    }
    for t in sorted(checks):
        if checks[t] not in ("ELIGIBLE", "FILTERED"):
            continue
        row = observe(levels(t, 1), days, single=True)
        if row["state"] in ("missing", "waiting"):
            continue
        result["usable"] += 1
        if row["state"] == "new":
            result["new"].append(t)
        # Keep the status for every evaluated ticker, including those outside a decline.
        row.pop("day", None)
        row.pop("single", None)
        result["stocks"][t] = row
    return result


def attach(audit, root, days, signal, book, series, checks):
    """Write only a separate diagnostic. An old/missing close cannot generate an alert."""
    audit.pop("risk_watch", None)
    try:
        if (
            not days
            or audit.get("quote_reference_session") != days[-1]
            or signal.get("day") != days[-1]
            or not audit.get("session_confirmed")
            or audit.get("intraday")
            or audit.get("quote_recovery")
            or {"UNCLOSED", "PREVIEW_ONLY"}.intersection(signal.get("issues", []))
        ):
            return
        audit["risk_watch"] = snapshot(
            root, days, signal, book, series, checks, audit.get("spy_prices") or {}
        )
    except Exception as exc:  # noqa: BLE001 - isolate the optional report
        logging.getLogger(__name__).warning(
            "Optional risk diagnostic unavailable (%s)", type(exc).__name__
        )


def market_fallback(audit, ingestion, day, observed):
    """Use only the separate macro batch if screening on exchange quotes failed.

    A same-day universe recovery cannot validate equities or account exposure.
    It also does not change the source of the S&P 500 and SPY time series.
    """
    if audit.get("risk_watch") or not day:
        return
    try:
        from app.p10_tracking import dates_through, when

        if (
            audit.get("quote_reference_session") != day
            or not audit.get("session_confirmed")
            or audit.get("intraday")
        ):
            return
        close, _, _ = when(day)
        if observed < close:
            return
        days = dates_through(day)
        index = observe(ingestion.get("p10_index") or {}, days)
        spy = observe(audit.get("spy_prices") or {}, days)
        if index["state"] == spy["state"] == "missing":
            return
        audit["risk_watch"] = {
            "version": VERSION,
            "day": day,
            "macro_only": True,
            "index": index,
            "spy": spy,
            "stocks": {},
            "checked": 0,
            "usable": 0,
            "new": [],
        }
    except Exception as exc:  # noqa: BLE001 - no dependency for account or screening logic
        logging.getLogger(__name__).warning(
            "Market observation unavailable (%s)", type(exc).__name__
        )
