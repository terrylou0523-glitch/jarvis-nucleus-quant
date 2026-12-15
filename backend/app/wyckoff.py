"""Causal Wyckoff accumulation observations shared by Jarvis and the event study.

See docs/wyckoff-protocol.md. All prices in a sequence must be on the same
adjusted basis. Missing sessions are explicit None entries, never compressed
away. No portfolio, quote, or trading code belongs in this module.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from math import isfinite
from statistics import median
from typing import NamedTuple

VERSION = "wyckoff-1"
WINDOW = 126
MAX_AGE = 84
CHART = 90
MARKET = ("SPY", "QQQ", "IWM")


class Bar(NamedTuple):
    day: str
    open: float
    high: float
    low: float
    close: float
    volume: float

    def valid(self):
        return (
            all(isfinite(x) and x > 0 for x in self[1:])
            and self.low <= min(self.open, self.close)
            and max(self.open, self.close) <= self.high
        )


class Event(NamedTuple):
    code: str
    day: str  # first observable close, not the date of a retrospective pivot
    price: float
    rv: float
    spread: float
    peak_day: str | None = None


class Reading(NamedTuple):
    phase: str  # "-" no qualifying base, A-E, X invalidated
    events: tuple[Event, ...]
    support: float | None
    resistance: float | None
    unit: float | None
    age: int
    warning: str | None


NONE = Reading("-", (), None, None, None, 0, None)


class Step(NamedTuple):
    index: int
    bar: Bar
    rv: float
    spread: float
    position: float
    previous: float

    def event(self, code, price, peak_day=None):
        return Event(code, self.bar.day, price, self.rv, self.spread, peak_day)


@dataclass(slots=True)
class Cycle:
    """Each qualifying low is an independent hypothesis with fixed price levels."""

    start: int
    unit: float
    sc: Bar
    events: tuple[Event, ...]
    phase: str = "A"
    peak: Bar | None = None
    st: Step | None = None
    swing: bool = False
    spring: Step | None = None
    sos: Step | None = None
    failed: int | None = None
    above: int = 0
    warning: str | None = None

    def mark(self, phase, event):
        self.phase = phase
        self.events += (event,)

    def reading(self, i):
        r = (
            self.peak.high
            if self.peak and any(e.code == "AR" for e in self.events)
            else None
        )
        return Reading(
            self.phase,
            self.events,
            self.sc.low,
            r,
            self.unit,
            i - self.start,
            self.warning,
        )

    def priority(self):
        # Do not replace a recent failure with a fresh tentative climax.
        return ("AXBCDE".index(self.phase), self.start)

    def advance(self, x: Step) -> bool:
        i, b = x.index, x.bar
        age, s, u = i - self.start, self.sc.low, self.unit
        if age > MAX_AGE:
            return False
        if self.failed is not None:
            return i - self.failed < 5
        self.warning = None
        if b.close < s:
            self.failed = i
            self.mark("X", x.event("LOST", b.close))
            return True
        if len(self.events) == 1:
            if age > 12:
                return False
            if self.peak is None or b.high > self.peak.high:
                self.peak = b
                return True
            if self.peak.high - s >= 2 * u and b.close <= self.peak.high - 0.75 * u:
                self.mark("A", x.event("AR", self.peak.high, self.peak.day))
            return True

        r = self.peak.high
        width = r - s
        self.above = self.above + 1 if b.close > r else 0
        if self.sos is not None:
            elapsed = i - self.sos.index
            if b.close < r - 0.5 * u or (b.close < r and x.previous < r):
                self.mark("X", x.event("FALSE", b.close))
                self.failed = i
            elif b.close < r:
                self.warning = "REENTRY"
            elif self.phase == "D":
                if (
                    elapsed >= 5
                    and self.above >= 5
                    and b.close > max(r + u, self.sos.bar.high)
                ):
                    self.mark("E", x.event("MARKUP", b.close))
                elif (
                    self.events[-1].code == "SOS"
                    and 2 <= elapsed <= 15
                    and abs(b.low - r) <= 0.6 * u
                    and b.close < x.previous
                    and x.rv <= 1
                    and x.spread <= 1
                ):
                    self.mark("D", x.event("LPS", b.low))
            return True

        if (
            self.st is not None
            and age >= 15
            and (
                b.close > r + 0.2 * u
                and b.close > x.previous
                and x.position >= 2 / 3
                and x.rv >= 1.3
                and x.spread >= 1.2
            )
        ):
            self.sos = x
            self.mark("D", x.event("SOS", b.close))
            return True
        if self.above >= 3:
            return False  # left the range without a qualifying SOS
        if b.close > r:
            self.warning = "WEAK_BREAK"
        elif b.high > r and b.close < r and x.rv >= 1.3 and x.position < 0.35:
            self.warning = "REJECTED"

        if self.st is None:
            if age > 35:
                return False
            if (
                age >= 5
                and s - 0.5 * u <= b.low <= s + 0.40 * width
                and b.close <= r
                and b.volume <= 0.85 * self.sc.volume
                and x.rv <= 1.1
                and b.high - b.low < self.sc.high - self.sc.low
            ):
                self.st = x
                self.mark("B", x.event("ST", b.low))
            return True

        since = i - self.st.index
        if self.spring is not None and i - self.spring.index > 10:
            self.mark("B", x.event("EXPIRED", b.close))
            self.spring = None
            self.swing = False
            return True
        if b.close <= r and age >= 15 and since >= 3:
            if self.spring is not None:
                sp = self.spring.bar
                if (
                    sp.low < b.low <= s + 0.4 * width
                    and b.volume < sp.volume
                    and x.rv <= 1
                    and b.high - b.low < sp.high - sp.low
                ):
                    self.mark("C", x.event("TEST", b.low))
                    self.spring = None
            elif self.phase == "B":
                if s - u <= b.low < s and x.position >= 0.5:
                    self.mark("C", x.event("SPRING", b.low))
                    self.spring = x
                elif (
                    since >= 5
                    and self.swing
                    and max(s, self.st.bar.low) < b.low <= s + 0.45 * width
                    and x.rv <= 1
                    and x.spread <= 1
                ):
                    self.mark("C", x.event("HL", b.low))
        if b.close >= s + 0.6 * width:
            self.swing = True
        return True


def replay(bars: Sequence[Bar | None]) -> Iterator[tuple[int, Reading, Step]]:
    """Yield immutable end-of-day states, using exactly the same support as the app.

    In a long replay, lag statistics only use 40 days and a candidate only
    lives 85 days. Replaying any valid 126-session suffix gives the same result.
    Breaks in the exchange calendar should be represented by None.
    """
    cycles: list[Cycle] = []
    volumes, ranges, true_ranges = (deque(maxlen=20) for _ in range(3))
    last_bad = -1
    for i, b in enumerate(bars):
        prev = bars[i - 1] if i else None
        if last_bad == i - 1:
            prev = None
        invalid = not b or not b.valid() or (prev and b.day <= prev.day)
        if invalid or (prev and not 0.50 <= b.close / prev.close <= 1.50):
            # A jump between sessions is a break, either endpoint can belong
            # to an uninterrupted suffix. A bad observation is unusable.
            last_bad = i if invalid else i - 1
            cycles.clear()
            volumes.clear()
            ranges.clear()
            true_ranges.clear()
            if invalid:
                continue
            prev = None
        span = b.high - b.low
        if i - last_bad > 40:
            base = median(ranges)
            if base > 0:
                loc = (b.close - b.low) / span if span else 0.5
                x = Step(i, b, b.volume / median(volumes), span / base, loc, prev.close)
                cycles = [cycle for cycle in cycles if cycle.advance(x)]
                if (
                    x.rv >= 1.5
                    and x.spread >= 1.2
                    and x.position >= 0.30
                    and prev.close < bars[i - 11].close
                    and b.low < min(t.low for t in bars[i - 20 : i])
                ):
                    top = max(t.close for t in bars[i - 40 : i])
                    unit = sum(true_ranges) / 20
                    if top - b.low >= max(0.06 * top, 3 * unit):
                        cycles.append(Cycle(i, unit, b, (x.event("SC", b.low),)))
                if i - last_bad >= WINDOW:
                    best = (
                        max(cycles, key=Cycle.priority).reading(i) if cycles else NONE
                    )
                    yield i, best, x
            else:
                cycles.clear()
        volumes.append(b.volume)
        ranges.append(span)
        true_ranges.append(
            max(b.high, prev.close) - min(b.low, prev.close) if prev else span
        )
