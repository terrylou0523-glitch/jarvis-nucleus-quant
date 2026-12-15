"""Dated paper-only P10 preview and close-to-close forward ledger.

This module reads no user data. It cannot submit orders or change JARVIS entry
permissions. Only a completed month-end observed before the next open can seed
a simulated rebalance. A missing fill never becomes a retroactive transaction.
"""

from __future__ import annotations

import math
import os
import time
from copy import deepcopy
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path

from app.p10 import CAP_LIMIT, RETAIN, VERSION, bull_state, rank, rate, targets
from app.p10_market import (
    acquire,
    positive,
    read_cache,
    reporting,
    universe,
    valid_quote,
    write_cache,
)
from app.p10_registry import resolve as resolve_issuers
from app.public_sources import exchange_close

FEES = 25
MISSING = float("nan")


@lru_cache(maxsize=1)
def calendar():
    import exchange_calendars

    return exchange_calendars.get_calendar("XNYS")


def dates_through(day):
    return calendar().sessions_window(day, -500).strftime("%Y-%m-%d").tolist()


def when(day):
    venue = calendar()
    nxt = venue.next_session(day)
    return (
        venue.session_close(day).to_pydatetime(),
        str(nxt.date()),
        venue.session_open(nxt).to_pydatetime(),
    )


def index_state(days, prices):
    values = [prices.get(d, [MISSING])[0] for d in days]
    if len(values) < 200 or not all(positive(v) for v in values[-200:]):
        return None
    market = bull_state(values)
    if market is None:
        return None
    average = math.fsum(values[-200:]) / 200
    return {
        "day": days[-1],
        "close": round(values[-1], 4),
        "sma": round(average, 4),
        "distance": round(values[-1] / average - 1, 6),
        "bull": market,
    }


def matches(bar, price):
    return bool(
        bar
        and len(bar) == 2
        and positive(bar[0])
        and positive(bar[1])
        and positive(price)
        and abs(bar[0] - price) <= max(0.01, price * 0.001)
    )


def verify_closes(audit, day, names, ingest, source):
    """Request proof for last-minute prints and missing second quotes only.

    A quote hold caused by a conflict is never released. A delayed screen cannot
    supply the closing price. The dated daily bar must also agree below.
    """
    close = when(day)[0].timestamp()
    held = set(ingest.get("quote_holds", {})) | set(audit.get("quote_holds", ()))
    extras = set(ingest.get("supplements", ())) | set(audit.get("supplements", ()))
    checked = {}
    attempts = 0
    stop_at = time.monotonic() + 60
    for t in dict.fromkeys(names):
        row = (audit.get("decisions") or {}).get(t, {})
        if not valid_quote(row, day) or t in extras:
            continue
        lag = close - row["quote_time"]
        provider = (audit.get("provider_prices") or {}).get(t)
        official = (audit.get("official") or {}).get(t)
        retry = t in held
        if lag > 60 or (lag <= 0 and not retry and official is None):
            continue
        if retry and (official is not None or not positive(provider)):
            continue
        if official is not None:
            # Already captured by the primary scanner. Reconcile with the
            # original daily bar even for a timely print, without another call.
            held.add(t)
        if official is None:
            if attempts >= 32 or time.monotonic() >= stop_at:
                continue
            attempts += 1
            try:
                official = source(t, day)
            except (OSError, ValueError, TypeError) as exc:
                if getattr(exc, "code", None) in (403, 429):
                    break
                continue
        if not positive(official):
            continue
        prices = [official, row["price"]]
        if provider is not None:
            prices.append(provider)
        if all(positive(v) for v in prices) and max(prices) - min(prices) <= max(
            0.01, min(prices) * 0.001
        ):
            checked[t] = {
                "quote_time": row["quote_time"],
                "exchange_close": official,
                "screen": row["price"],
                "provider": provider,
                "retry": retry,
            }
    return checked, held, attempts


def corroborate(inputs, day, checked, held):
    """Require agreement among every available quote, including the adjusted feed."""
    accepted = {}
    for t, evidence in checked.items():
        bar = inputs.get(t, {}).get(day)
        values = [evidence["exchange_close"], evidence["screen"]]
        if evidence["provider"] is not None:
            values.append(evidence["provider"])
        if not matches(bar, evidence["exchange_close"]):
            continue
        values.append(bar[0])
        if max(values) - min(values) <= max(0.01, min(values) * 0.001):
            accepted[t] = dict(evidence, daily_close=bar[0])
    for t in held - accepted.keys():
        inputs.pop(t, None)
    return accepted


def window(days, prices):
    """Use only the exchange sessions ending at the signal date."""
    moves = []
    for prev, cur in zip(days[-253:-1], days[-252:]):
        a = prices.get(prev, [None, None])[1]
        b = prices.get(cur, [None, None])[1]
        moves.append(b / a - 1 if positive(a) and positive(b) else MISSING)
    return [prices.get(d, [MISSING])[0] for d in days[-20:]], moves


def screen(day, days, scope, series):
    """Retain explicit unavailable, short-history and failed categories for all 500 names."""
    if len(days) < 253 or days[-1] != day or sorted(set(days)) != days:
        raise ValueError("Expected complete session calendar")
    valid = {}
    results = {}
    unresolved = []
    insufficient = []
    rows = []
    for n, (sym, cik, cap, price) in enumerate(scope, 1):
        prices = series.get(sym, {})
        now = prices.get(day)
        if not matches(now, price):
            unresolved.append(sym)
            results[sym] = "CLOSE_MISSING" if not now else "PRICE_CONFLICT"
            continue
        raw, moves = window(days, prices)
        if sum(map(math.isfinite, moves)) < 240 or not all(
            map(math.isfinite, moves[-126:])
        ):
            # A recently listed stock is screened but does not qualify. An interior
            # gap in an established series is separately flagged as a data gap.
            if len(prices) < 253 and all(
                map(math.isfinite, moves[-min(252, max(1, len(prices) - 1)) :])
            ):
                insufficient.append(sym)
                results[sym] = "SHORT_HISTORY"
            else:
                unresolved.append(sym)
                results[sym] = "HISTORY_GAP"
            continue
        value = rate(raw, moves)
        if value is None:
            results[sym] = "FILTERED"
            continue
        results[sym] = "ELIGIBLE"
        rows.append((sym, cik, value))
        valid[sym] = {
            "ticker": sym,
            "cap_rank": n,
            "price": round(price, 4),
            "momentum": round(value, 8),
            "ex_best": round((1 + value) / (1 + max(moves[-126:])) - 1, 8),
        }
    ranked = rank(rows)
    return {
        "qualified": len(ranked),
        "assessed": len(scope) - len(unresolved),
        "size": len(scope),
        "shortlist": [
            dict(rank=i, **valid[t]) for i, t in enumerate(ranked[:RETAIN], 1)
        ],
        "missing": unresolved,
        "short_history": insufficient,
        "checks": results,
    }, ranked


def money(book):
    return book["cash"] + math.fsum(book["positions"].values())


def apply_weights(book, weights):
    """Pay one-way costs on buys and sells. Reduce targets to finance those costs."""
    if (
        not all(positive(w) for w in weights.values())
        or sum(weights.values()) > 1 + 1e-12
    ):
        raise ValueError("Unfunded position")
    before = money(book)
    old = book["positions"]
    fee = 0.0
    for _ in range(16):
        nxt = {t: (before - fee) * v for t, v in weights.items()}
        volume = math.fsum(
            abs(nxt.get(t, 0.0) - old.get(t, 0.0))
            for t in sorted(nxt.keys() | old.keys())
        )
        fee = volume * FEES / 10000
    cash = before - fee - math.fsum(nxt.values())
    if cash < -1e-10 * before:
        raise ValueError("Unable to fund fee")
    book.update(positions=nxt, cash=max(0.0, cash), fees=book["fees"] + fee)
    return fee


def begin():
    return {
        "version": VERSION,
        "day": None,
        "first": None,
        "cash": 1.0,
        "positions": {},
        "issuers": {},
        "fees": 0.0,
        "peak": 1.0,
        "drawdown": 0.0,
        "spy": 1.0,
        "bull": None,
        "pending": None,
        "fills": 0,
        "skipped": 0,
    }


def advance(old, signal, observed, series, spy, discounts, ciks):
    """Start with cash. Record only prices actually seen after a live signal.
    The caller commits the new state atomically or retains the prior state.
    """
    d = signal["day"]
    close, nxt, opening = when(d)
    if old.get("version") != VERSION:
        raise ValueError("Unrecognized forward ledger")
    if observed.tzinfo is None or observed < close:
        return old, "BEFORE_CLOSE"
    if old["day"] and old["day"] >= d:
        return old, "ALREADY_OBSERVED"
    book = deepcopy(old)
    prev = book["day"]
    pending = book["pending"]
    event = "NO_POSITION"
    if prev:
        if not all(positive(spy.get(day)) for day in [prev, d]):
            return old, "MARK_MISSING"
        sessions = calendar().sessions_in_range(prev, d).strftime("%Y-%m-%d").tolist()
        if len(sessions) < 2:
            return old, "MARK_MISSING"
        for day in sessions[1:]:
            if book["cash"] > 1.0e-12:
                ir = discounts.get(day[:7])
                if ir is None or not -5 <= ir <= 30:
                    return old, "RATE_MISSING"
                book["cash"] *= 1.0 + ir / 25200
            for t, initial in list(book["positions"].items()):
                if t != "SPY" and str(ciks.get(t) or "") != book["issuers"].get(t):
                    return old, "ISSUER_CHANGED"
                item = series.get(t, {})
                a = spy.get(prev) if t == "SPY" else item.get(prev, [None, None])[1]
                b = spy.get(day) if t == "SPY" else item.get(day, [None, None])[1]
                if not positive(a) or not positive(b):
                    return old, "MARK_MISSING"
                book["positions"][t] = initial * b / a
            book["peak"] = max(book["peak"], money(book))
            book["drawdown"] = max(book["drawdown"], 1 - money(book) / book["peak"])
            prev = day
        book["spy"] *= spy[d] / spy[book["day"]]
        event = "MARKED"
    if pending:
        if pending["for_day"] > d:
            return old, "NOT_DUE"
        available = (
            pending["for_day"] == d
            and observed < opening
            and all(
                positive(spy.get(d))
                if t == "SPY"
                else str(ciks.get(t) or "") == pending["issuers"].get(t)
                and all(positive(p) for p in series.get(t, {}).get(d, [None]))
                and len(series[t][d]) == 2
                for t in pending["weights"]
            )
        )
        if not available:
            if pending["for_day"] == d and observed < opening:
                return old, "FILL_MISSING"
            book["skipped"] += 1
            event = "MISSED_CLOSE"
        else:
            fee = apply_weights(book, pending["weights"])
            book.update(
                bull=pending["bull"],
                issuers=pending["issuers"],
                fills=book["fills"] + 1,
                last_fill={"signal": pending["day"], "day": d, "fee": fee},
            )
            book["drawdown"] = max(book["drawdown"], 1 - money(book) / book["peak"])
            event = "FILLED"
        book["pending"] = None
    if d[:7] != nxt[:7] and observed < opening:
        if not signal["ready"]:
            # A subsequent same-day repair can still lock a genuine completed signal.
            return old, "INCOMPLETE_MONTH"
        bull = signal["index"]["bull"]
        desired = targets(
            bull,
            [r["ticker"] for r in signal["shortlist"]],
            book["positions"],
            book["bull"],
        )
        if bull != book["bull"] or set(desired) != set(book["positions"]):
            ids = {t: str(ciks[t]) for t in desired if t != "SPY"}
            book["pending"] = {
                "day": d,
                "for_day": nxt,
                "bull": bull,
                "weights": desired,
                "issuers": ids,
                "observed": observed.isoformat(),
            }
            if not book["first"]:
                book["first"] = d
            event = "LOCKED"
        else:
            event = "UNCHANGED"
    if not book["first"]:
        return old, "WAIT_MONTH_END"
    book["day"] = d
    return book, event


def rates_by_month(rates, days):
    lookup = {}
    for key in sorted(rates):
        if key <= days[-1] and math.isfinite(rates[key]):
            lookup[key[:7]] = (key, rates[key])
    result = {}
    for m in {s[:7] for s in days}:
        prior = sorted(s for s in lookup if s < m)
        if not prior:
            continue
        dt, ir = lookup[prior[-1]]
        if (datetime.fromisoformat(m + "-01") - datetime.fromisoformat(dt)).days <= 8:
            result[m] = ir
    return result


def display(book):
    nav = money(book)
    held = {t: round(v / nav, 8) for t, v in book["positions"].items()}
    return {
        "first": book["first"],
        "through": book["day"],
        "fills": book["fills"],
        "skipped": book["skipped"],
        "last_fill": book.get("last_fill"),
        "exposure": round(sum(held.values()), 8),
        "positions": held,
        "net": round(nav - 1, 8) if book["fills"] else None,
        "spy": round(book["spy"] - 1, 8) if book["fills"] else None,
        "drawdown": round(book["drawdown"], 8) if book["fills"] else None,
        "due": book["pending"]["for_day"] if book["pending"] else None,
    }


def assemble(
    audit,
    day,
    days,
    scope,
    metrics,
    registry,
    series,
    observed,
    book,
    prior_scope=(),
    verified=None,
):
    """Produce a diagnostic preview even when an actionable monthly signal is impossible."""
    side = index_state(days, series.get("^GSPC", {}))
    verified = verified or {}
    # For corroborated symbols the actual closing bar supersedes the earlier
    # last sale in the display. Keep the unmodified snapshot in the audit.
    final = [
        (t, c, m, verified[t]["daily_close"] if t in verified else p)
        for t, c, m, p in scope
    ]
    result, ranked = screen(day, days, final, series)
    result["ranked"] = ranked
    close, nxt, opening = when(day)
    spy = audit.get("spy_prices") or {}
    issues = []
    if not side:
        issues.append("INDEX")
    if not positive(spy.get(day)):
        issues.append("BENCHMARK")
    if (
        not audit.get("session_confirmed")
        or observed < close
        or day != audit.get("quote_reference_session")
    ):
        issues.append("UNCLOSED")
    if not registry or not all(
        p.get("checked") and p.get("current", True) for p in registry
    ):
        issues.append("FILINGS")
    if (
        metrics["inspected"] != audit.get("total_exchange_equities")
        or not metrics["domestic"]
        or metrics["priced"] < 0.95 * metrics["domestic"]
        or metrics["missing_ids"] > 0.05 * metrics["inspected"]
    ):
        issues.append("UNIVERSE")
    if audit.get("quote_recovery"):
        issues.append("RECOVERED")
    if audit.get("decisions") and any(
        audit["decisions"][t]["quote_time"] < close.timestamp() and t not in verified
        for t, *_ in scope
    ):
        issues.append("STALE")
    if set(metrics["excluded"]) & set(prior_scope):
        issues.append("PRIOR_MISSING")
    if len(scope) != CAP_LIMIT or result["missing"]:
        issues.append("COVERAGE")
    if audit.get("intraday") or observed >= opening:
        issues.append("PREVIEW_ONLY")
    result.update(
        version=VERSION,
        day=day,
        index=side,
        month_end=day[:7] != nxt[:7],
        observed=observed.isoformat(),
        next_session=nxt,
        ready=not issues,
        issues=issues,
        fees=FEES,
        coverage={k: v for k, v in metrics.items() if k != "excluded"},
    )
    if side is not None and (result["ready"] or not side["bull"]):
        result["preview"] = targets(
            side["bull"],
            [r["ticker"] for r in result["shortlist"]],
            book["positions"],
            book["bull"],
        )
    else:
        result["preview"] = None
    return result


def scope_changes(original, current):
    """Explain a new constituent, issuer or screen decision independently of rank."""
    changes = []
    for ticker in sorted(original.keys() | current.keys()):
        before = original.get(ticker)
        after = current.get(ticker)
        # Changes of capitalization rank alone do not alter a screening result.
        if before and after and before[1:] == after[1:]:
            continue
        changes.append(
            {
                "ticker": ticker,
                "cap_before": before[0] if before else None,
                "cap_after": after[0] if after else None,
                "status_before": before[2] if before else None,
                "status_after": after[2] if after else None,
                "issuer_changed": bool(before and after and before[1] != after[1]),
            }
        )
    return changes


def publish(out, conn, scan, ciks, *, clock=None, cache=None):
    """Append a dated public research record. Never ingest the user's private holdings."""
    root = Path(out) / "history" / "p10"
    day = scan["as_of_date"]
    audit = scan["full_market_audit"]
    if not audit.get("session_confirmed") or day != audit.get(
        "quote_reference_session"
    ):
        return {"version": VERSION, "day": day, "ready": False, "issues": ["UNCLOSED"]}
    records = sorted(root.glob("????-??-??.json.gz"))
    prior = read_cache(records[-1]) if records else {}
    if records and (prior.get("version") != VERSION or not prior.get("book")):
        raise ValueError("P10 ledger requires review")
    if prior and prior["day"] > day:
        raise ValueError("Out-of-order P10 session")
    recorded = prior.get("day") == day and prior["signal"].get("ready")
    book = prior["book"] if prior else begin()
    days = dates_through(day)
    if cache is None and os.environ.get("SCAN_INPUT_CACHE"):
        cache = Path(os.environ["SCAN_INPUT_CACHE"]) / "p10"
    close, _, _ = when(day)
    dates, registry = reporting(day, cache)
    ids, dates, registry, verified_ids, provenance = resolve_issuers(
        root, day, clock() if clock else datetime.now(UTC), close, ciks, dates, registry
    )
    top, coverage = universe(audit, ids, dates)
    active = set(book["positions"]) | set(
        (book.get("pending") or {}).get("weights", {})
    )
    names = ["^GSPC", *sorted(active - {"SPY"}), *[t[0] for t in top]]
    ingest = scan["ingestion"]
    checked, held, attempts = verify_closes(
        audit,
        day,
        names,
        ingest,
        lambda ticker, stamp: exchange_close(ticker, stamp, report_throttle=True),
    )
    if held:
        ingest = dict(ingest, quote_holds=dict.fromkeys(held - checked.keys(), True))
    inputs, stats = acquire(conn, names, days, ingest, cache)
    verified = corroborate(inputs, day, checked, held)
    stats.update(close_lookups=attempts, close_confirmed=len(verified))
    separate = {
        t: {"daily": round(p["daily_close"], 4), "official": p["exchange_close"]}
        for t, p in verified.items()
        if abs(p["daily_close"] - p["exchange_close"]) >= 0.005
    }
    if separate:
        stats["separate_closes"] = separate
    # Check all held names and pending trades, even after a drop out of the top 500.
    # A previous session's reference is never an identity source for fills or marks.
    for t in active - {"SPY"}:
        row = (audit.get("decisions") or {}).get(t, {})
        if (
            not valid_quote(row, day)
            or (row["quote_time"] < close.timestamp() and t not in verified)
            or not matches(inputs.get(t, {}).get(day), row.get("price"))
        ):
            inputs.pop(t, None)
    observed = clock() if clock else datetime.now(UTC)
    earlier = prior.get("scope", {})
    if prior.get("day") == day:
        earlier = prior.get("previous", ())
    signal = assemble(
        audit,
        day,
        days,
        top,
        coverage,
        registry,
        inputs,
        observed,
        book,
        earlier,
        verified,
    )
    from app.risk_watch import attach

    ratings = signal.pop("checks")
    ranked = signal.pop("ranked")
    checks = {t: [n, cik, ratings[t]] for n, (t, cik, _, _) in enumerate(top, 1)}
    stats.update(provenance)
    signal["sources"] = stats
    if registry and registry[-1].get("reference"):
        signal["sources"]["issuer_reference"] = registry[-1]["reference"]
    if recorded:
        # Every run re-screens the full directory. Keep the first complete close
        # immutable and report any later diagnostic changes separately.
        from app.p10_lookup import read_lookup

        frozen = deepcopy(prior["signal"])
        lookup = read_lookup(out, frozen)
        original = prior.get("scope") or {}
        changes = scope_changes(original, checks)
        same_scope = not changes
        same_ranks = None
        moves = []
        if lookup and signal["ready"]:
            order = sorted(
                (r["rank"], t)
                for t, r in lookup["stocks"].items()
                if r["reason"] == "PASS"
            )
            same_ranks = ranked == [t for _, t in order]
            if not same_ranks:
                old = {t: n for n, t in order}
                new = {t: n for n, t in enumerate(ranked, 1)}
                moves = [
                    {"ticker": t, "before": old.get(t), "after": new.get(t)}
                    for t in sorted(old.keys() | new.keys())
                    if old.get(t) != new.get(t)
                ]
        frozen["recheck"] = {
            "observed": signal["observed"],
            "inspected": coverage["inspected"],
            "match": signal["ready"]
            and same_scope
            and same_ranks is True
            and coverage["digest"] == frozen["coverage"]["digest"]
            and signal["shortlist"] == frozen["shortlist"]
            and signal["index"] == frozen["index"],
            "decisions_match": same_scope,
            "scope_changes": changes if signal["ready"] else None,
            "ranking_match": same_ranks,
            "rank_changes": moves,
            "separate_closes": separate,
            "index_match": signal["index"] == frozen["index"],
            "issues": signal["issues"],
            **provenance,
        }
        # A repeat scan may refresh the diagnostic only, never the frozen book.
        attach(audit, root, days, signal, book, inputs, ratings)
        return frozen
    if "UNCLOSED" in signal["issues"] or "PREVIEW_ONLY" in signal["issues"]:
        signal.update(forward=display(book), event="PREVIEW_ONLY")
        return signal
    new, event = advance(
        book,
        signal,
        observed,
        inputs,
        audit.get("spy_prices") or {},
        audit.get("p10_rates") or {},
        verified_ids,
    )
    signal.update(forward=display(new), event=event)
    if event in ("FILL_MISSING", "MARK_MISSING", "RATE_MISSING", "ISSUER_CHANGED"):
        signal["ready"] = False
        signal["issues"].append(event)
    attach(audit, root, days, signal, new, inputs, ratings)
    record = {
        "version": VERSION,
        "day": day,
        "signal": signal,
        "event": event,
        "registry": registry,
        "book": new,
        "scope": checks,
        "previous": sorted(earlier),
        "closing_checks": verified,
        "excluded": coverage["excluded"],
    }
    if (
        not prior
        or prior["day"] != day
        or signal["ready"]
        or (
            new != book
            or signal.get("assessed", 0) >= prior["signal"].get("assessed", 0)
        )
    ):
        write_cache(root / (day + ".json.gz"), record)
        if signal["ready"]:
            from app.p10_lookup import write_lookup

            write_lookup(out, record, audit, days, ids, dates, inputs)
    return signal
