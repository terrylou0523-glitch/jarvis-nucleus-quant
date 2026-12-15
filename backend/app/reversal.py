"""Causal close-only research screen shared by the app and the event study.

No account data, ranking input, trades or forecasts. All offsets are trading
sessions. Data gaps must be resolved by the caller, never forward filled.
"""

from __future__ import annotations

import itertools
import math
from collections import deque
from dataclasses import dataclass, field

RULES = ("dip", "rsi", "bounce", "breakout", "confirm", "ma50")


@dataclass
class Episode:
    start: int
    low: int
    marks: dict[str, tuple[int, int]] = field(default_factory=dict)
    end: int | None = None
    reason: str = "open"
    oversold: bool = False
    under: bool = False
    above: int = 0


def episodes(prices, *, single=False):
    """First signal and its THEN-known floor, per method per correction.

    Include the recovery close. A time-expired observation cannot restart
    while the trigger is still true. When the warm-up ends in a correction,
    withhold observations until a reset has actually been seen.
    """
    enter, reset = (0.8, 0.9) if single else (0.9, 0.95)
    active = None
    history = []
    armed = False
    high = deque()
    for i, val in enumerate(prices):
        if not (val > 0 and math.isfinite(val)):
            raise ValueError("A complete positive close series is required")
        while high and high[0] <= i - 252:
            high.popleft()
        while high and val >= prices[high[-1]]:
            high.pop()
        high.append(i)
        if i < 251:
            continue
        peak = prices[high[0]]
        if active is None:
            if val >= reset * peak:
                armed = True
            if not armed or val > enter * peak:
                continue
            active = Episode(i, i)
            history.append(active)
            armed = False

        if val <= prices[active.low]:
            active.low = i
        marks = active.marks
        marks.setdefault("dip", (i, active.low))
        if "rsi" not in marks:
            delta = [prices[k] - prices[k - 1] for k in range(i - 13, i + 1)]
            total = math.fsum(abs(x) for x in delta)
            if total:
                rsi = 100 * math.fsum(x for x in delta if x > 0) / total
                if rsi <= 30:
                    active.oversold = True
                elif active.oversold:
                    marks["rsi"] = (i, active.low)
        jump = val >= 1.05 * prices[active.low]
        breakout = val > max(prices[i - 10 : i])
        if jump:
            marks.setdefault("bounce", (i, active.low))
        if breakout:
            marks.setdefault("breakout", (i, active.low))
        if (
            jump
            and breakout
            and i - active.low >= 3
            and val > math.fsum(prices[i - 19 : i + 1]) / 20
        ):
            marks.setdefault("confirm", (i, active.low))
        if val <= math.fsum(prices[i - 49 : i + 1]) / 50:
            active.under = True
            active.above = 0
        elif active.under:
            active.above += 1
            if active.above >= 2:
                marks.setdefault("ma50", (i, active.low))
        if val >= reset * peak or i - active.start + 1 >= 252:
            active.end = i
            armed = val >= reset * peak
            active.reason = "recovered" if armed else "expired"
            active = None
    return history, armed


def observe(prices, sessions, *, single=False):
    """Current close status. Never call a past confirmation a fresh signal."""
    day = sessions[-1] if sessions else None
    pending = {"day": day, "state": "missing"}
    if len(sessions) < 252 or not all(a < b for a, b in itertools.pairwise(sessions)):
        return pending
    # Use a contiguous suffix only. A stale last quote invalidates the screen.
    values = []
    for d in reversed(sessions):
        value = prices.get(d)
        if (
            not isinstance(value, (float, int))
            or isinstance(value, bool)
            or not math.isfinite(value)
            or value <= 0
        ):
            break
        values.append(float(value))
    if len(values) < 252:
        return pending
    values.reverse()
    days = sessions[-len(values) :]
    history, armed = episodes(values, single=single)
    peak = max(values[-252:])
    now = values[-1]
    result = {
        "day": day,
        "state": "outside" if armed else "waiting",
        "samples": len(values),
        "drawdown": round(1 - now / peak, 7),
        "single": bool(single),
    }
    if not history:
        return result
    event = history[-1]
    if event.end is not None and event.end != len(values) - 1:
        return result
    low = event.low
    result.update(
        state="watch",
        since=days[event.start],
        low_day=days[low],
        age=len(values) - low - 1,
        bounce=round(now / values[low] - 1, 7),
        above20=now > math.fsum(values[-20:]) / 20,
        above10=now > max(values[-11:-1]),
        jumped=now >= values[low] * 1.05,
        phase=event.reason,
    )
    if "confirm" in event.marks:
        signal, floor = event.marks["confirm"]
        breached = next(
            (i for i in range(signal + 1, len(days)) if values[i] < values[floor]), None
        )
        result.update(
            state="broken" if breached else "new" if days[signal] == day else "seen",
            signal=days[signal],
            anchor=days[floor],
            breached=days[breached] if breached else None,
        )
    return result
