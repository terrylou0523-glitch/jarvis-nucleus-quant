"""Pure, read-only decision functions for the exploratory monthly P10 model.

Returns must be split- and distribution-adjusted changes through the signal close.
Prices are contemporaneous nominal closes. Neither input can contain a later day.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from math import fsum, isfinite, log1p, prod

VERSION = "P10-20261214"
CAP_LIMIT = 500
HOLDINGS = 10
RETAIN = 20


def rate(prices: Sequence[float], changes: Sequence[float]) -> float | None:
    """Return six-month total return if the price/history/trend screen passes."""
    result = assess(prices, changes)
    return result["momentum"] if result["reason"] == "PASS" else None


def assess(prices: Sequence[float], changes: Sequence[float]) -> dict:
    """Explain the first failing rule in the same order as the monthly scorer."""
    if len(changes) != 252 or len(prices) != 20:
        return {"reason": "HISTORY"}
    if not isfinite(prices[-1]) or prices[-1] < 5:
        return {"reason": "PRICE"}
    if sum(isfinite(p) and p > 0 for p in prices) < 18:
        return {"reason": "TRADING"}
    last = changes[-126:]
    if not all(isfinite(r) and r > -1.0 for r in last):
        return {"reason": "HISTORY"}
    gross = prod(1.0 + r for r in last)
    if not isfinite(gross):
        return {"reason": "HISTORY"}
    if sum(isfinite(r) and r > -1.0 for r in changes[:126]) < 114:
        return {"reason": "HISTORY"}
    best = max(last)
    stats = {"momentum": gross - 1.0, "ex_best": gross / (1.0 + best) - 1.0}
    if gross <= 1.0:
        return {"reason": "MOMENTUM", **stats}
    if gross <= 1.0 + best:
        return {"reason": "ONE_DAY", **stats}
    # The oldest of 252 closing levels includes the first return. Work backwards
    # to avoid quantizing intermediate adjusted closes or using a terminal price.
    level = 1.0
    trail = [level]
    for change in reversed(changes[1:]):
        if isfinite(change) and change > -1.0:
            level /= 1.0 + change
        trail.append(level)
    total = fsum(trail[:200])
    high = max(trail)
    stats.update(vs_sma=200.0 / total - 1.0, vs_high=1.0 / high - 1.0)
    if total >= 200.0:
        return {"reason": "TREND", **stats}
    if 0.85 * high > 1.0:
        return {"reason": "HIGH", **stats}
    return {"reason": "PASS", **stats}


def rank(candidates: Iterable[tuple[str | int, str | int, float]]) -> list:
    """Input tuples are (instrument key, issuer key, score). Highest class wins."""
    used = set()
    ordered = []
    for key, issuer, score in sorted(
        (v for v in candidates if isfinite(v[2]) and v[2] > 0),
        key=lambda v: (-round(log1p(v[2]), 12), v[0]),
    ):
        if issuer in used or not isfinite(score) or score <= 0:
            continue
        used.add(issuer)
        ordered.append(key)
    return ordered


def bull_state(
    index_closes: Sequence[float], previous: bool | None = None
) -> bool | None:
    """Apply hysteresis to index closes in chronological order. Unknown stays unknown."""
    value = previous
    for k in range(199, len(index_closes)):
        values = index_closes[k - 199 : k + 1]
        if not all(isfinite(p) and p > 0 for p in values):
            value = None
            continue
        average = fsum(values) / 200.0
        if values[-1] > average * 1.01:
            value = True
        elif values[-1] <= average * 0.99:
            value = False
    return value


def targets(
    bull: bool, ranked: Sequence, current: Sequence, previous_bull: bool, *, spy="SPY"
) -> dict:
    """This is a hypothetical target. The caller must wait for the next close."""
    if type(bull) is not bool:
        raise ValueError("Market signal missing")
    if not bull:
        return {spy: 0.25}
    if len(ranked) != len(set(ranked)) or spy in ranked:
        raise ValueError("Duplicate or invalid candidate")
    keep = [symbol for symbol in ranked[:RETAIN] if previous_bull and symbol in current]
    names = (keep + [symbol for symbol in ranked if symbol not in keep])[:HOLDINGS]
    return dict.fromkeys(names, 1.0 / HOLDINGS)
