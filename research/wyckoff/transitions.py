"""Descriptive follow-up of the original base for 20 trading sessions.

Start with a displayed, first-time event from the frozen study. For follow-up
keep this specific SC even if a newer pattern wins display priority. Neither
an index exit nor a different low should change what counts as confirmation.
"""

import argparse
from collections import Counter
from math import isclose, isfinite
from pathlib import Path
from statistics import median

import numpy as np
import pandas as pd

from data import market
from data import wyckoff as w
from study import write

TARGETS = {
    "SC": ("AR", "ST", "SOS"),
    "AR": ("ST",),
    "ST": ("SOS",),
    "SPRING": ("TEST",),
    "HL": ("SOS",),
    "TEST": ("SOS",),
    "SOS": ("MARKUP",),
    "LPS": ("MARKUP",),
}
HORIZON = 20


def step(i, tape):
    b = tape[i]
    past = tape[i - 20 : i]
    assert len(past) == 20
    width = b.high - b.low
    base = median(x.high - x.low for x in past)
    if base <= 0:
        return None
    return w.Step(
        i,
        b,
        b.volume / median(x.volume for x in past),
        width / base,
        (b.close - b.low) / width if width else 0.5,
        tape[i - 1].close,
    )


def follow(entry, tape):
    """All days from the SC warm-up through the horizon have valid OHLCV."""
    i = entry.i
    start = i - entry.age
    b = tape[start]
    assert b.day == entry.start and tape[i].day == entry.date
    assert isclose(b.low, entry.support, rel_tol=1e-8)
    unit = (
        sum(
            max(tape[k].high, tape[k - 1].close) - min(tape[k].low, tape[k - 1].close)
            for k in range(start - 20, start)
        )
        / 20
    )
    cycle = w.Cycle(start, unit, b, (step(start, tape).event("SC", b.low),))
    for k in range(start + 1, i + 1):
        x = step(k, tape)
        if x is None or not cycle.advance(x):
            raise ValueError("Visible event could not be reconstructed")
    mark = cycle.events[-1]
    assert mark.day == entry.date and mark.code == entry.event
    assert cycle.phase == entry.phase
    assert isclose(mark.rv, entry.volume_ratio, rel_tol=1e-8)
    assert isclose(mark.spread, entry.spread_ratio, rel_tol=1e-8, abs_tol=1e-9)
    if isfinite(entry.resistance):
        assert isclose(cycle.reading(i).resistance, entry.resistance, rel_tol=1e-8)
    terminal = "active"
    milestones = {}
    for k in range(i + 1, i + HORIZON + 1):
        tick = step(k, tape)
        if tick is None:
            terminal = "unreadable"
            break
        if not cycle.advance(tick):
            terminal = "ended"
            break
        new = cycle.events[-1]
        if new.day != tape[k].day:
            continue
        if new.code in ("FALSE", "LOST"):
            terminal = new.code
            break
        # A test after expiry can only belong to another Spring.
        if new.code == "TEST" and "EXPIRED" in milestones:
            continue
        milestones.setdefault(new.code, k - i)
    return terminal, milestones


def group(source, days, names, values, events):
    counts = Counter()
    outcomes = {k: [] for k in TARGETS}
    for j, rows in events.loc[events.event.isin(TARGETS)].groupby("j"):
        assert set(rows.symbol) == {names[j]}
        tape = [w.Bar(d, *a) for d, a in zip(days, values[:, j].tolist())]
        for e in rows.itertuples():
            counts[e.event] += 1
            if not isfinite(e.raw20):
                continue
            terminal, milestones = follow(e, tape)
            # The CSV support is rounded. Re-evaluate on the exact original basis.
            floor = tape[e.i - e.age].low
            held = min(b.close for b in tape[e.i + 1 : e.i + HORIZON + 1]) >= floor
            assert held == bool(e.held)
            outcomes[e.event].append((terminal, milestones, held))
    results = []
    for k, targets in TARGETS.items():
        paths = outcomes[k]
        stops = Counter(stop for stop, _, _ in paths)
        for target in targets:
            reached = [m[target] for _, m, _ in paths if target in m]
            results.append(
                {
                    "source": source,
                    "event": k,
                    "target": target,
                    "signals": counts[k],
                    "complete": len(paths),
                    "missing": counts[k] - len(paths),
                    "reached": len(reached),
                    "median_days": median(reached) if reached else None,
                    "active": stops["active"],
                    "ended": stops["ended"],
                    "lost": stops["LOST"],
                    "false_break": stops["FALSE"],
                    "unreadable": stops["unreadable"],
                    "failed_after_target": sum(
                        stop in ("FALSE", "LOST") and target in m
                        for stop, m, h in paths
                    ),
                    "failed_but_held": sum(
                        stop in ("FALSE", "LOST") and h for stop, m, h in paths
                    ),
                    "held": sum(h for _, _, h in paths),
                }
            )
    return results


def run(work, etfs, dest):
    rows = []
    for src in ("main", "replication", "bridge"):
        with np.load(work / f"{src}.npz") as files:
            events = pd.read_csv(
                work / "out" / f"{src}_events.csv.gz",
                keep_default_na=False,
                na_values=[""],
            )
            rows += group(
                src,
                files["days"].tolist(),
                files["names"].tolist(),
                files["bars"],
                events,
            )
    days, values = market(etfs)
    events = pd.read_csv(
        work / "out" / "etf_events.csv.gz", keep_default_na=False, na_values=[""]
    )
    for sym in w.MARKET:
        rows += group(
            sym, days.tolist(), w.MARKET, values, events[events.symbol == sym]
        )
    write(pd.DataFrame(rows), dest, "transitions.csv")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    for f in ("work", "etfs", "dest"):
        p.add_argument(f, type=Path)
    a = p.parse_args()
    run(a.work, a.etfs, a.dest)
