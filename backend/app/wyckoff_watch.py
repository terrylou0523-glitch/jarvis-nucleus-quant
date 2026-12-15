"""Read-only Wyckoff report from the existing US scan. No account or order access."""

from __future__ import annotations

import itertools
import json
import logging
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from statistics import fmean, median

from app.p10_market import positive, valid_quote
from app.wyckoff import (
    CHART,
    MARKET,
    MAX_AGE,
    VERSION,
    WINDOW,
    Bar,
    breakout_checks,
    replay,
    secondary_checks,
    spring_checks,
)

LOG = logging.getLogger(__name__)


def capture(frame):
    """Keep actual OHLCV, never synthesize an index candle or impute a missing day."""
    try:
        cols = ["Open", "High", "Low", "Close", "Volume", "Adj Close"]
        if (
            frame is None
            or frame.empty
            or not frame.index.is_unique
            or not frame.index.is_monotonic_increasing
        ):
            return []
        out = []
        for d, *values in frame[cols].tail(WINDOW).itertuples(index=True, name=None):
            row = [float(v) for v in values]
            if not all(map(positive, row)):
                return []
            out.append([d.date().isoformat(), *row])
        return out
    except (TypeError, AttributeError, KeyError, ValueError, OverflowError):
        return []


def candles(rows, days):
    """Align to the exchange calendar, including unexpected closures.

    Input columns are day, split-adjusted OHLC, split-adjusted volume and
    adjusted close. Adjust all prices for distributions in current dollars.
    Reject large basis changes when the volume basis cannot be verified.
    """
    if len(days) != WINDOW or any(a >= b for a, b in itertools.pairwise(days)):
        return [], "GAP"
    if len(rows) < WINDOW:
        return [], "SHORT"
    bars = []
    factor = None
    for d, row in zip(days, rows[-WINDOW:]):
        if len(row) != 7 or row[0] != d:
            return [], "GAP"
        if not all(map(positive, row[1:])):
            return [], "INVALID"
        day, o, h, lo, close, v, adj = row
        if not (lo <= min(o, close) <= max(o, close) <= h):
            return [], "INVALID"
        current = adj / close
        if factor and not 0.8 <= current / factor <= 1.2:
            return [], "ADJUSTMENT"
        if bars and not 0.50 <= adj / bars[-1].close <= 1.50:
            return [], "ADJUSTMENT"
        factor = current
        # On a high/low close, (adj / close) * close can be one ULP
        # below/above adj. The raw bounds were checked before conversion.
        bars.append(
            Bar(day, o * factor, max(h * factor, adj), min(lo * factor, adj), adj, v)
        )
    out = [
        Bar(
            b.day,
            b.open / factor,
            b.high / factor,
            b.low / factor,
            b.close / factor,
            b.volume,
        )
        for b in bars
    ]
    if not all(b.valid() for b in out):
        return [], "INVALID"
    return out, None


def next_check(bars, reading, step):
    """Explain a pending test at this close. Never score or forecast an event.

    An earlier AR, ST or Spring is required. On the confirming close for that
    precursor the next test cannot yet have been observed. Use the same full
    precision bars and predicates as replay, before rounding for the interface.
    """
    if reading.phase not in ("A", "B", "C") or not reading.resistance:
        return None
    last = reading.events[-1]
    age, r, unit = reading.age, reading.resistance, reading.unit
    if last.code == "AR":
        if last.day == step.bar.day:
            return None
        sc = bars[step.index - age]
        flags = secondary_checks(step, age, sc, r, unit)
        target, left = "ST", 35 - age
    elif last.code == "SPRING":
        if last.day == step.bar.day:
            return None
        start = next(i for i, b in enumerate(bars) if b.day == last.day)
        elapsed = step.index - start
        flags = spring_checks(step, elapsed, bars[start], reading.support, r)
        target, left = "TEST", min(10 - elapsed, MAX_AGE - age)
    else:
        if reading.events[2].day == step.bar.day:
            return None
        flags = breakout_checks(step, age, r, unit)
        target, left = "SOS", MAX_AGE - age
    return {
        "target": target,
        "day": step.bar.day,
        "low": round(step.bar.low, 4),
        "left": left,
        "checks": flags,
    }


def analyse(rows, days, benchmark=None):
    bars, error = candles(rows, days)
    if error:
        return {"error": error}, []
    obs = next(replay(bars), None)
    if not obs or obs[0] != len(bars) - 1:
        return {"error": "INVALID"}, []
    _, reading, x = obs
    b = bars[-1]
    last = [k.close for k in bars[-50:]]
    ma20 = fmean(last[-20:])
    ma50 = fmean(last)
    trend = (
        "UP" if b.close > ma20 > ma50 else "DOWN" if b.close < ma20 < ma50 else "MIXED"
    )
    gain = (b.close / bars[-21].close - 1) * 100
    up, down = 0, 0
    for old, new in zip(bars[-21:-1], bars[-20:]):
        if new.close > old.close:
            up += new.volume
        elif new.close < old.close:
            down += new.volume
    detail = {
        "phase": reading.phase,
        "trend": trend,
        "close": round(b.close, 4),
        "ret20": round(gain, 2),
        "rel20": round(gain - benchmark, 2) if benchmark is not None else None,
        "dd40": round((b.close / max(last[-40:]) - 1) * 100, 2),
        "rv": round(x.rv, 2),
        "spread": round(x.spread, 2),
        "upVol": round(100 * up / (up + down), 1) if up + down else None,
        "lo20": round(min(z.low for z in bars[-20:]), 4),
        "hi20": round(max(z.high for z in bars[-20:]), 4),
    }
    if reading.phase != "-":
        detail.update(
            age=reading.age,
            s=round(reading.support, 4),
            unit=round(reading.unit, 4),
            r=round(reading.resistance, 4) if reading.resistance else None,
            events=[
                [e.code, e.day, round(e.price, 4), round(e.rv, 2), round(e.spread, 2)]
                + ([e.peak_day] if e.peak_day else [])
                for e in reading.events
            ],
        )
        if reading.warning:
            detail["warning"] = reading.warning
        pending = next_check(bars, reading, x)
        if pending:
            detail["pending"] = pending
    else:
        # Observable tests only. Never sum these to a "chance of a bottom".
        top = max(z.close for z in bars[-41:-1])
        tr = fmean(
            max(k.high, a.close) - min(k.low, a.close)
            for a, k in zip(bars[-22:-2], bars[-21:-1])
        )
        detail["sc"] = [
            x.previous < bars[-12].close
            and b.low < min(z.low for z in bars[-21:-1])
            and top - b.low >= max(0.06 * top, 3 * tr),
            x.rv >= 1.5,
            x.spread >= 1.2,
            x.position >= 0.30,
        ]
    chart = []
    for i in range(WINDOW - CHART, WINDOW):
        bar = bars[i]
        typical = median(k.volume for k in bars[i - 20 : i])
        chart.append([*[round(x, 4) for x in bar[1:5]], round(bar.volume / typical, 2)])
    return detail, chart


def confirmed(audit, day, observed):
    from app.p10_tracking import when

    if (
        not day
        or audit.get("quote_reference_session") != day
        or audit.get("session_confirmed") is not True
    ):
        return False
    if audit.get("quote_recovery") or observed.tzinfo is None:
        return False
    # An intraday sweep sometimes carries a separately sealed previous close.
    # Never promote the partial session to daily data.
    if audit.get("intraday") and (
        (audit.get("close_source") or {}).get("day") != day
        or audit["intraday"].get("day", "") <= day
    ):
        return False
    return observed >= when(day)[0]


def histories(conn, days, ingestion):
    """Bound the query to the same trading sessions as the current scan."""
    until = days[-1]
    accepted = {s for s, d in ingestion.get("quote_dates", {}).items() if d == until}
    panels = {}
    if accepted:
        for t, *values in conn.execute(
            """SELECT ticker, trade_date, open_price, high_price, low_price,
                      close_price, volume, adj_close FROM daily_market_data
               WHERE trade_date BETWEEN ? AND ? ORDER BY ticker, trade_date""",
            (days[0], until),
        ):
            if t in accepted:
                panels.setdefault(t, []).append(values)
    # Only existing third-party fetches may supplement the panel.
    for t, data in (ingestion.get("wyckoff_extra") or {}).items():
        if t not in MARKET and t != "^GSPC" and t not in accepted:
            panels[t] = data
    return panels


def availability(t, stock, rec, rows, ingest, day):
    """A data conflict overrides every technical interpretation."""
    row = stock.get("row") if stock else None
    if t in (ingest.get("quote_holds") or {}) or (
        row and row.get("quote_hold") is not False
    ):
        return "HOLD"
    if row and (
        row.get("ticker") != t
        or row.get("quote_date") != day
        or not positive(row.get("price"))
    ):
        return "STALE"
    if not row and not valid_quote(rec, day):
        return "STALE"
    if not rows:
        return "NO_BARS"
    if rows[-1][0] != day:
        return "STALE"
    close = rows[-1][4]
    if not positive(close):
        return "INVALID"
    if row and abs(row["price"] - close) > 0.00501:
        return "HOLD"
    if valid_quote(rec, day) and abs(rec["price"] / close - 1) > 0.01:
        return "HOLD"
    return None


def snapshot(conn, scan, stocks, observed, *, repair_cache=None):
    from app import wyckoff_reference
    from app.p10_tracking import calendar, dates_through
    from app.wyckoff_recheck import Recheck

    day = scan["as_of_date"]
    audit = scan["full_market_audit"]
    ingest = scan["ingestion"]
    board = {"version": VERSION, "day": day, "ready": False}
    if not confirmed(audit, day, observed):
        return dict(board, reason="SESSION"), {}
    days = dates_through(day)[-WINDOW:]
    if len(days) != WINDOW or days[-1] != day:
        return dict(board, reason="CALENDAR"), {}
    market = {}
    reference = None
    for t in MARKET:
        history = ingest.get("wyckoff_market", {}).get(t) or []
        try:
            detail, chart = analyse(history, days, reference)
            expected = (scan.get("regime") or {}).get(t.lower() + "_close")
            if (
                not detail.get("error")
                and positive(expected)
                and abs(detail["close"] - expected) > 0.0051
            ):
                detail, chart = {"error": "HOLD"}, []
        except (IndexError, TypeError, ValueError, ArithmeticError):
            detail, chart = {"error": "INVALID"}, []
        if not detail.get("error"):
            if t == "SPY":
                reference = detail["ret20"]
            detail["bars"] = chart
        market[t] = detail
    by_name = histories(conn, days, ingest)
    repair = Recheck(repair_cache, days, audit, ingest)
    dated = wyckoff_reference.read(days)
    supplemented = 0
    counts = Counter()
    excluded = Counter()
    summaries = {}
    extras = {}
    labels = {}
    records = audit.get("decisions") or {}
    # Include the entire roster. Do not start from the shortlist, a preset,
    # a research score, market regime or the user's holdings.
    for t in sorted(records.keys() | stocks.keys()):
        rec = records.get(t, {})
        stock = stocks.get(t)
        rows = by_name.get(t, [])
        try:
            error = availability(t, stock, rec, rows, ingest, day)
            detail, chart = (
                ({"error": error}, []) if error else analyse(rows, days, reference)
            )
            if not stock and error == "NO_BARS":
                previous = wyckoff_reference.match(dated, t, rec, day, reference)
                if previous:
                    detail = previous
                    supplemented += 1
            # Only a malformed full window with an already verified current
            # quote can trigger a recheck. Never splice days into the old panel.
            if (
                stock
                and not error
                and detail.get("error") == "INVALID"
                and len(rows) == WINDOW
            ):
                fresh = repair.try_panel(t, rows)
                if fresh and not availability(t, stock, rec, fresh, ingest, day):
                    verified, replacement = analyse(fresh, days, reference)
                    if not verified.get("error"):
                        detail, chart = verified, replacement
                        detail["rechecked"] = True
                        repair.stats["restored"] += 1
        except (IndexError, TypeError, ValueError, ArithmeticError):
            detail, chart = {"error": "INVALID"}, []
        if detail.get("error"):
            reason = detail["error"]
            excluded[reason] += 1
            labels[t] = reason
        else:
            counts[detail["phase"]] += 1
            labels[t] = detail.get("events", [["NONE"]])[-1][0]
            if not stock:
                extras[t] = dict(
                    detail,
                    name=str((rec.get("listing") or {}).get("name") or "")[:140],
                    mcap=rec.get("market_cap")
                    if positive(rec.get("market_cap"))
                    else 0,
                )
        if stock:
            summaries[t] = (detail, chart)
    # Session length is context, never a retroactive rescaling of volume.
    short = {str(d.date()) for d in calendar().early_closes}
    board.update(
        ready=True,
        shortDays=[d for d in days[-CHART:] if d in short],
        days=days[-CHART:],
        market=market,
        counts=dict(counts),
        checked=len(labels),
        roster=len(records),
        usable=sum(counts.values()),
        excluded=dict(excluded),
        extra=extras,
        # Keep the reason searchable for names with no dossier. A missing
        # ticker should not look like a fully evaluated negative reading.
        missing={
            t: reason
            for t, reason in labels.items()
            if t not in stocks and t not in extras
        },
        reports=len(stocks),
        daily_references=supplemented,
        rechecks=dict(repair.stats),
    )
    # Frozen outcomes belong to this rule version only. Never inject a
    # retrospective outcome table into a point-in-time replay.
    try:
        file = Path(__file__).with_name("wyckoff_history.json")
        history = json.loads(file.read_text(encoding="utf-8"))
        if history["version"] == VERSION and day >= history["date"]:
            board["history"] = history
    except (OSError, ValueError, KeyError, TypeError):
        LOG.warning("Optional Wyckoff reference table unavailable")
    return board, (summaries, labels)


def attach(conn, scan, stocks, observed=None, *, repair_cache=None):
    """No failed diagnostic may change ranks, portfolios or publication readiness."""
    audit = scan["full_market_audit"]
    records = audit.get("decisions") or {}
    audit.pop("wyckoff", None)
    for item in stocks.values():
        item.pop("wyckoff", None)
        item.pop("wyBars", None)
    for rec in records.values():
        rec.pop("wy_state", None)
    try:
        board, result = snapshot(
            conn, scan, stocks, observed or datetime.now(UTC), repair_cache=repair_cache
        )
        if board.get("ready"):
            summaries, labels = result
            for t, (detail, chart) in summaries.items():
                stocks[t]["wyckoff"] = detail
                if chart:
                    stocks[t]["wyBars"] = chart
            for t, rec in records.items():
                rec["wy_state"] = labels[t]
        audit["wyckoff"] = board
    except Exception as exc:  # noqa: BLE001 - diagnostics must never disable the main scan.
        LOG.warning("Optional Wyckoff data unavailable (%s)", type(exc).__name__)
        audit["wyckoff"] = {
            "version": VERSION,
            "day": scan.get("as_of_date"),
            "ready": False,
            "reason": "DATA",
        }
