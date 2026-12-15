"""Descriptive joint market & stock context, outside the primary hypothesis.

Do not choose a regime, threshold or strategy from this comparison.
"""

from argparse import ArgumentParser
from pathlib import Path

import exchange_calendars as xc
import numpy as np
import pandas as pd
from data import market
from evaluate import net, summary, write


def spy_context(etfs):
    days, values = market(etfs)
    close = pd.Series(values[:, 0, 3], index=days)
    ma20 = close.rolling(20).mean()
    ma50 = close.rolling(50).mean()
    labels = np.select(
        [(close > ma20) & (ma20 > ma50), (close < ma20) & (ma20 < ma50)],
        ["UP", "DOWN"],
        default="MIXED",
    )
    return pd.Series(labels, index=days).where(ma50.notna() & close.notna())


def run(src, etfs, out):
    labels = spy_context(etfs)
    # Every complete SOS in the registered sample belongs to exactly one group.
    rows = []
    for source in ("main", "replication", "bridge", "extension"):
        if source == "bridge":
            tape = pd.read_csv(src / "bridge_events.csv.gz")
            tape = tape.loc[tape.event.eq("SOS")].copy()
        else:
            tape = pd.read_csv(out / (source + "_sos.csv"))
        tape["trend"] = tape.date.map(labels)
        assert tape.trend.notna().all()
        for state, e in tape.groupby("trend"):
            result = summary(e)
            rows.append(dict(source=source, trend=state, **result))
    by_market = write(rows, out, "by_market")
    print(
        by_market[["source", "trend", "paired", "days", "pair", "ci_lo", "ci_hi"]]
        .round(5)
        .to_string(index=False)
    )
    # Market breadth observations at the last scheduled session of each month.
    # Never replace a missing month end with an earlier, better covered day.
    benchmark = pd.read_csv(src / "etf_baseline.csv.gz")
    spy = benchmark[benchmark.symbol.eq("SPY")].set_index("date").raw20
    rows = []
    for source in ("main", "replication", "bridge"):
        c = pd.read_csv(src / (source + "_coverage.csv"))
        ends = c.groupby(c.date.str[:7]).tail(1).copy()
        if source == "replication":
            ends = ends[ends.date <= "2024-06-30"]
        ends["trend"] = ends.date.map(labels)
        ends["fwd"] = net(ends.date.map(spy))
        ends["base"] = (ends.B + ends.C) / ends.eligible.replace(0, np.nan)
        ends["strong"] = (ends.D + ends.E) / ends.eligible.replace(0, np.nan)
        for key, x in ends.groupby("trend"):
            use = x.dropna(subset=["base", "fwd"])
            rows.append(
                {
                    "source": source,
                    "trend": key,
                    "months": len(x),
                    "valid": len(use),
                    "mean_coverage": (use.eligible / use.members).mean(),
                    "mean_base": use.base.mean(),
                    "mean_strong": use.strong.mean(),
                    "mean_spy20": use.fwd.mean(),
                    "rho_base": use.base.rank().corr(use.fwd.rank()),
                    "rho_strong": use.strong.rank().corr(use.fwd.rank()),
                }
            )
    write(rows, out, "month_end")
    main = pd.read_csv(out / "main_sos.csv")
    # Sensitivity to holiday sessions. Exclude the whole SC-to-SOS span
    # if it touches an early close. Do not search for a different threshold.
    venue = xc.get_calendar("XNYS", start="2011-01-01", end="2026-12-14")
    short = set(venue.early_closes.strftime("%Y-%m-%d"))
    affected = main.apply(
        lambda e: any(e.start <= day <= e.date for day in short), axis=1
    )
    write(
        [{"excluded": int(affected.sum()), **summary(main[~affected])}],
        out,
        "short_sessions",
    )
    settled = main.dropna(subset=["raw20"])
    original = settled[settled.held == 1]
    write(
        [
            {
                "settled": len(settled),
                "support_held": len(original),
                "support_held_but_loss": int((net(original.raw20) < 0).sum()),
                "median_open_to_support": (1 - settled.support / settled.next).median(),
                "positive": int((net(settled.raw20) > 0).sum()),
                "missing_outcome": len(main) - len(settled),
            }
        ],
        out,
        "support",
    )


if __name__ == "__main__":
    p = ArgumentParser()
    for name in ("src", "etfs", "out"):
        p.add_argument(name, type=Path)
    a = p.parse_args()
    run(a.src, a.etfs, a.out)
