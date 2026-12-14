"""Historical forecast proxy, ineligible for confirmatory inference. Matched fiscal ends only."""

from pathlib import Path
import pandas as pd
import numpy as np
import hashlib


def precompute():
    src = Path("eps/eps_estimate.csv")
    with src.open("rb") as f:
        assert (
            hashlib.file_digest(f, "sha256").hexdigest()
            == "95f3f496be079f750de6a03c7b6bf68646f8a40e053cd9564f3883f681016ed5"
        )
    tick = set(pd.read_csv("universe.csv").ticker)
    frames = []
    for z in pd.read_csv(
        src,
        chunksize=200000,
        usecols=[
            "date",
            "act_symbol",
            "period",
            "period_end_date",
            "consensus",
            "count",
        ],
    ):
        z["ticker"] = z.act_symbol.str.replace(".", "-", regex=False)
        frames.append(
            z[
                z.ticker.isin(tick) & z.period.isin(["Current Quarter", "Next Quarter"])
            ].drop(columns="act_symbol")
        )
    pd.concat(frames).to_csv(
        "eps_history.csv.gz", index=False, compression={"method": "gzip", "mtime": 0}
    )


def pairs(d):
    # Pair before filtering out any current observation, so staleness and invalid
    # observations never trigger a fallback to a different current quarter.
    d = d.rename(columns=dict(period_end_date="fiscal"))
    d = d.sort_values(["date", "ticker", "period"])
    a = d[d.period == "Current Quarter"].rename(
        columns=dict(date="observed", consensus="now", count="cnt")
    )
    a = a.assign(target=a.observed - pd.Timedelta(30, "D")).dropna(subset=["fiscal"])
    # merge_asof prefers earlier dates for equally close matches.
    b = d.rename(
        columns=dict(date="earlier", consensus="then", count="old_cnt")
    ).dropna(subset=["fiscal"])
    x = pd.merge_asof(
        a,
        b,
        by=["ticker", "fiscal"],
        left_on="target",
        right_on="earlier",
        tolerance=pd.Timedelta(5, "D"),
        direction="nearest",
    )
    x = x.drop(columns=["target", "period_x", "period_y"])
    x["days"] = (x.observed - x.earlier).dt.days
    assert not x.duplicated(["ticker", "observed"]).any()
    fresh = (x.fiscal - x.observed).dt.days.between(-90, 100)
    valid = (
        x.days.between(25, 35)
        & fresh
        & x.cnt.ge(5)
        & x.old_cnt.ge(5)
        & x["now"].between(0.00001, 999, inclusive="left")
        & x["then"].between(0.00001, 999, inclusive="left")
    )
    x["rate"] = (x["now"] / x["then"] - 1).where(valid)
    return x


def add_revisions(panel):
    d = pd.read_csv("eps_history.csv.gz", parse_dates=["date", "period_end_date"])
    p = pairs(d)
    log = (
        pd.read_csv("eps/dated.csv", parse_dates=["date", "available"])
        .groupby("date")
        .available.min()
    )
    p["posted"] = p.observed.map(log)
    p["old_posted"] = p.earlier.map(log)
    x = pd.merge_asof(
        panel.sort_values("signal"),
        p.sort_values("observed"),
        by="ticker",
        left_on="signal",
        right_on="observed",
        tolerance=pd.Timedelta(10, "D"),
        allow_exact_matches=False,
    )
    x["revision_backfill"] = x.rate
    # Guard against delayed adjustment. No look-forward to split dates beyond the signal.
    for t, q in x[x.rate.notna()].groupby("ticker"):
        b = pd.read_csv(
            "prices/" + t + ".csv.gz", parse_dates=["date"], usecols=["date", "split"]
        )
        for when in b.date[b.split.ne(0)]:
            mask = (q.earlier - pd.Timedelta(30, "D") <= when) & (q.signal >= when)
            x.loc[q.index[mask], "revision_backfill"] = np.nan
    ok = (
        (x.posted >= x.observed)
        & (x.posted < x.signal)
        & (x.old_posted >= x.earlier)
        & (x.old_posted < x.observed)
    )
    x["revision"] = x.revision_backfill.where(ok)
    return x.drop(columns=["rate", "now", "then"]).sort_values(["month", "ticker"])


if __name__ == "__main__":
    precompute()
