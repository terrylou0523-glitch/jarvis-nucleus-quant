"""Signals built exclusively from contemporaneous inputs and earlier observations."""

from collections import defaultdict
from statistics import median
from app.trader_lab import revision, EXPERIMENTS, BLENDS, number
import math

STRATEGIES = (
    *EXPERIMENTS,
    "QUALITY_GROWTH",
    "GARP",
    "EPS_REVISION",
    "EARNINGS_DRIFT",
    "SECTOR_ROTATION",
)


def enrich_signals(rows, history, day):
    sectors = defaultdict(list)
    for row in rows:
        if row.get("mom3") is not None and not row.get("quote_hold"):
            sectors[row["sector"]].append(row["mom3"])
        row["revision_status"] = revision(row, history, day)
    scores = {k: median(v) for k, v in sectors.items() if len(v) >= 5}
    for r in rows:
        r["sector_momentum"] = scores.get(r["sector"])


def research_picks(usable, mode):
    if mode in BLENDS:
        # Three slots per sleeve. Never double the exposure to a duplicate.
        eligible = [r for r in usable if not r.get("trade_hold")]
        sleeves = [
            sorted(
                [r for r in eligible if number(r.get(k)) and r[k] > 0],
                key=lambda r: (-r[k], r["ticker"]),
            )
            for k in ("mom_12_2", "op_proxy")
        ]
        if not all(sleeves):
            return []
        used, chosen = set(), []
        for _ in range(3):
            for sleeve in sleeves:
                r = next((r for r in sleeve if r["ticker"] not in used), None)
                if r:
                    chosen.append(r)
                    used.add(r["ticker"])
        return chosen

    def metric(r):
        growth = r.get("earnings_growth")
        if mode == "VCP_STAGED":
            if r.get("confirmed") and r.get("st2") and not r.get("trade_hold"):
                return r.get("rs") or 0
        elif mode == "BREAKOUT_55":
            if (
                (r.get("channel55") or 0) > 0
                and r["price"] > r["channel55"]
                and (r.get("rel_volume") or 0) >= 1.5
            ):
                return r["price"] / r["channel55"] - 1
        elif mode == "QUALITY_GROWTH":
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
            window = r.get("windows", {}).get("5", {})
            if (
                (r.get("surprise") or 0) > 0
                and (window.get("drift") or 0) > 0
                and (window.get("drift_vs_sector") or 0) > 0
                and (r.get("days_since_event") or 0) <= 20
            ):
                return window["drift_vs_sector"]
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

    for keys in (common[-20:], common):
        try:
            if correlation([a[d] for d in keys], [b[d] for d in keys]) >= 0.75:
                return True
        except StatisticsError:
            continue
    return False


def trading_cost(row, notional, base_bps):
    adv = row.get("dollar_volume")
    impact = (
        min(100, 10000 * (row.get("volatility") or 0.04) * math.sqrt(notional / adv))
        if adv and adv > 0
        else 100
    )
    stress = base_bps >= 20
    spread = row.get("stress_spread" if stress else "cost_spread")
    if not number(spread) or spread <= 0:
        spread = max(row.get("spread_bps") or 0, 130 if stress else 35)
    return min(0.25, (base_bps / 10) * (10 + spread / 2 + impact) / 10000)
