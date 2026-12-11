"""Signals built exclusively from contemporaneous inputs and earlier observations."""

from collections import defaultdict
from statistics import median
from datetime import date
import math

STRATEGIES = (
    "QUALITY_GROWTH",
    "GARP",
    "EPS_REVISION",
    "EARNINGS_DRIFT",
    "SECTOR_ROTATION",
)


def enrich_signals(rows, history, day):
    sectors = defaultdict(list)
    for row in rows:
        t = row["ticker"]
        if row.get("mom3") is not None and not row.get("quote_hold"):
            sectors[row["sector"]].append(row["mom3"])
        current = row.get("eps_forward")
        if not current:
            continue
        for obs in reversed(history):
            age = (date.fromisoformat(day) - date.fromisoformat(obs["date"])).days
            if age < 20 or age > 45:
                continue
            old = obs.get("estimates", {}).get(t)
            if old and old[0] and old[1] and row.get("eps_period") == old[1]:
                row["revision"] = (current - old[0]) / abs(old[0])
                break
    scores = {k: median(v) for k, v in sectors.items() if len(v) >= 5}
    for r in rows:
        r["sector_momentum"] = scores.get(r["sector"])


def research_picks(usable, mode):
    def metric(r):
        growth = r.get("earnings_growth")
        if mode == "QUALITY_GROWTH":
            if (
                (r.get("roic") or 0) >= 0.15
                and (growth or 0) > 0.1
                and r.get("cashflow_growing")
            ):
                return r["roic"] + min(growth, 1)
        elif mode == "GARP":
            if (growth or 0) > 0 and (r.get("trailing_pe") or 0) > 0:
                peg = r["trailing_pe"] / (100 * min(growth, 0.5))
                if peg <= 1.5:
                    return -peg
        elif mode == "EPS_REVISION":
            if (r.get("revision") or 0) > 0.02:
                return r["revision"]
        elif mode == "EARNINGS_DRIFT":
            if (r.get("surprise") or 0) > 0 and (r.get("post_return") or 0) > 0:
                return r["post_return"]
        elif (r.get("sector_momentum") or 0) > 0 and (r.get("rs") or 0) >= 70:
            return r["sector_momentum"], r["rs"]

    picks = [(metric(r), r) for r in sorted(usable, key=lambda r: r["ticker"])]
    return [
        r
        for score, r in sorted(
            (p for p in picks if p[0] is not None), key=lambda p: p[0], reverse=True
        )
    ]


def risk_scale(volatility, dte, correlated_weight):
    scale = min(1, 0.02 / max(volatility or 0.04, 0.001))
    if dte is not None and 0 <= dte <= 5:
        scale *= 0.5
    if correlated_weight >= 0.25:
        scale *= 0.5
    return scale


def correlated(a, b):
    common = sorted(set(a) & set(b))[-60:]
    if len(common) < 20:
        return False
    from statistics import correlation, StatisticsError

    try:
        return correlation([a[d] for d in common], [b[d] for d in common]) >= 0.75
    except StatisticsError:
        return False


def trading_cost(row, notional, base_bps):
    adv = row.get("dollar_volume")
    impact = (
        0
        if not adv
        else min(
            100, 100 * (row.get("volatility") or 0.04) * 100 * math.sqrt(notional / adv)
        )
    )
    return base_bps / 10000 * (1 + ((row.get("spread_bps") or 0) / 2 + impact) / 10)
