"""Public stock-by-stock explanations, separate from the immutable P10 ledger.

A lookup can only describe a fully observed close. Recomputing a display must
match the original universe, individual outcomes, shortlist and timing. No
private holdings, unadjusted histories or user queries belong in this file.
"""

import logging
from pathlib import Path

from app.p10 import CAP_LIMIT, RETAIN, VERSION, assess, rank
from app.p10_market import positive, read_cache, universe, write_cache

log = logging.getLogger(__name__)


def location(out, day):
    return Path(out) / "history" / "p10" / "lookup" / f"{day}.json.gz"


def identity(signal):
    return {
        "version": signal["version"],
        "day": signal["day"],
        "observed": signal["observed"],
        "digest": signal["coverage"]["digest"],
    }


def matches_signal(view, signal):
    """Require the same complete session even if the page holds a later recheck."""
    if not signal or not signal.get("ready") or signal.get("issues") or not view:
        return False
    try:
        if (
            signal["version"] != VERSION
            or signal["assessed"] != CAP_LIMIT
            or signal["size"] != CAP_LIMIT
            or any(view.get(k) != v for k, v in identity(signal).items())
        ):
            return False
        stocks = view["stocks"]
        if len(stocks) != CAP_LIMIT or {
            row["cap_rank"] for row in stocks.values()
        } != set(range(1, CAP_LIMIT + 1)):
            return False
        tickers = list(stocks)
        for excluded in view["outside"].values():
            tickers.extend(excluded)
        if len(tickers) != signal["coverage"]["inspected"] or len(set(tickers)) != len(
            tickers
        ):
            return False
        winners = sorted(
            (r["rank"], t) for t, r in stocks.items() if r["reason"] == "PASS"
        )
        if len(winners) != signal["qualified"] or [n for n, t in winners] != list(
            range(1, len(winners) + 1)
        ):
            return False
        expected = [
            dict(
                ticker=t,
                **{
                    k: stocks[t][k]
                    for k in ("rank", "cap_rank", "price", "momentum", "ex_best")
                },
            )
            for _, t in winners[:RETAIN]
        ]
        return expected == signal["shortlist"]
    except (KeyError, TypeError, ValueError, AttributeError):
        return False


def read_lookup(out, signal):
    if not signal or not signal.get("ready") or signal.get("version") != VERSION:
        return None
    data = read_cache(location(out, signal["day"]))
    return data if matches_signal(data, signal) else None


def explain(record, audit, days, ciks, filings, history):
    from app.p10_tracking import matches, window

    signal = record["signal"]
    day = signal["day"]
    if (
        not signal["ready"]
        or days[-1] != day
        or day != audit["quote_reference_session"]
    ):
        raise ValueError("Only the original completed session may be explained")
    outside = {}
    top, coverage = universe(audit, ciks, filings, excluded_by_reason=outside)
    if {k: v for k, v in coverage.items() if k != "excluded"} != signal["coverage"]:
        raise ValueError("Issuer membership or capitalization changed")
    stocks = {}
    eligible = []
    for n, (ticker, cik, _, screen_price) in enumerate(top, 1):
        cap_rank, issuer, state = record["scope"][ticker]
        if cap_rank != n or issuer != cik:
            raise ValueError("Issuer or cap rank changed")
        proof = record["closing_checks"].get(ticker, {})
        price = proof.get("daily_close", screen_price)
        bars = history[ticker]
        if not matches(bars.get(day), price):
            raise ValueError("Daily close mismatch")
        raw, changes = window(days, bars)
        check = assess(raw, changes)
        valid = sum(positive(bars.get(d, [None, None])[1]) for d in days[-253:])
        if state == "SHORT_HISTORY":
            if check["reason"] == "PASS" or ticker not in signal["short_history"]:
                raise ValueError("History status changed")
            check = {"reason": "SHORT_HISTORY", "observations": valid}
        elif state != ("ELIGIBLE" if check["reason"] == "PASS" else "FILTERED"):
            raise ValueError("Individual decision changed")
        if state == "ELIGIBLE":
            eligible.append((ticker, cik, check["momentum"]))
        item = {k: round(v, 8) if isinstance(v, float) else v for k, v in check.items()}
        item.update(
            cap_rank=n,
            price=round(price, 4),
            name=str(audit["decisions"][ticker]["listing"].get("name", ""))[:144],
        )
        if positive(proof.get("exchange_close")):
            item["official"] = round(proof["exchange_close"], 4)
        stocks[ticker] = item
    ranked = rank(eligible)
    retained = {}
    for i, ticker in enumerate(ranked, 1):
        stocks[ticker]["rank"] = i
        retained[record["scope"][ticker][1]] = ticker
    for ticker, cik, _ in eligible:
        if ticker != retained[cik]:
            stocks[ticker].update(reason="DUPLICATE", kept=retained[cik])
    view = {**identity(signal), "outside": outside, "stocks": stocks}
    if not matches_signal(view, signal):
        raise ValueError("Ranking or count disagrees with original observation")
    return view


def write_lookup(out, record, audit, days, ids, filings, inputs):
    """A rendering problem must not stop an otherwise valid market observation."""
    try:
        view = explain(record, audit, days, ids, filings, inputs)
        write_cache(location(out, record["day"]), view)
    except (
        ValueError,
        KeyError,
        IndexError,
        TypeError,
        OSError,
        ArithmeticError,
    ) as exc:
        log.warning("P10 lookup unavailable (%s)", type(exc).__name__)
