"""Separate descriptive 2026 replay. Never used to select or change a rule."""

import sqlite3
from argparse import ArgumentParser
from pathlib import Path

import numpy as np
import pandas as pd
from data import AMBIGUOUS, calendar, market, roster
from evaluate import summary, write
from study import features, match, score, walk

START, END = "2026-01-01", "2026-12-11"


def panel(raw, dbfile):
    days = calendar("2025-01-01", END)
    names, member = roster(raw, days, END)
    db = sqlite3.connect(dbfile.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)
    try:
        db.execute("PRAGMA trusted_schema=OFF")
        df = pd.read_sql_query(
            """SELECT Ticker,Date,Open,High,Low,Close,Volume FROM daily_prices
                             WHERE Date >= ? AND Date <= ?""",
            db,
            params=(days[0].item(), END),
        )
    finally:
        db.close()
    df["Ticker"] = df.Ticker.str.replace(".", "-", regex=False)
    if df.duplicated(["Ticker", "Date"]).any():
        raise ValueError("Duplicate ticker/date")
    values = np.full((len(days), len(names), 5), np.nan)
    for sym, b in df.groupby("Ticker", sort=False):
        path = raw / "ya" / (sym + ".csv.gz")
        if sym not in names or not path.exists():
            continue
        ref = pd.read_csv(path, index_col="date").reindex(days)
        bars = b.set_index("Date").reindex(days)
        # The database is an incremental, auto-adjusted daily feed.
        # Align each bar to a single cash/split basis and remove conflicts.
        factors = ref.adj_close / bars.Close
        aligned = bars[["Open", "High", "Low", "Close", "Volume"]].to_numpy(
            float, copy=True
        )
        aligned[:, :4] *= factors.to_numpy()[:, None]
        ok = ((bars.Open * factors / ref.adj_open - 1).abs() <= 0.005) & (
            (bars.Volume / ref.volume - 1).abs() <= 0.10
        )
        ok &= (factors.between(0.5, 1.5)) & (ref.volume > 0)
        aligned[:, 4] = ref.volume.to_numpy(float)
        aligned[~ok.to_numpy()] = np.nan
        if sym in AMBIGUOUS:
            a, z = AMBIGUOUS[sym]
            aligned[(days >= a) & (days < z)] = np.nan
        values[:, names.index(sym)] = aligned
    return days, names, member, values


def run(raw, dbfile, etfs, out):
    days, names, member, values = panel(raw, dbfile)
    dates, etf = market(etfs)
    ix = np.searchsorted(dates, days)
    assert np.array_equal(dates[ix], days)
    events, valid, advanced, _, ok, cut = walk(days, names, member, values, START, END)
    sos = events[events.event == "SOS"].copy()
    peers, distance = match(sos, names, valid, advanced, features(values, valid))
    if (peers < 0).any():
        raise ValueError("Missing peers")
    sos["controls"] = [" ".join(names[j] for j in h) for h in peers]
    sos["distance"] = distance
    sos["ever_removed"] = [int(not x) for x in member[-1, sos.j]]
    paired = score(sos, values, ok, cut, days, etf[ix, :1], peers).sort_values(
        ["date", "symbol"]
    )
    paired["horizon20"] = [days[i + 20] if i + 20 < len(days) else "" for i in paired.i]
    write(paired.to_dict(orient="records"), out, "extension_sos")
    hits = member & (days[:, None] >= START)
    result = dict(
        first=days[days >= START][0],
        last=days[-1],
        members=hits.sum(),
        eligible=valid.sum(),
        rate=valid.sum() / hits.sum(),
        **summary(paired),
    )
    write([result], out, "extension")
    print(result)


if __name__ == "__main__":
    p = ArgumentParser()
    for name in ("raw", "db", "etfs", "out"):
        p.add_argument(name, type=Path)
    a = p.parse_args()
    run(a.raw, a.db, a.etfs, a.out)
