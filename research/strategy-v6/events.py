"""First-filed profitability and common-manager disclosure breadth on the information clock."""

import numpy as np
import pandas as pd
from config import DATA


def attach_asof(panel, until):
    x = panel.copy()
    x["day"] = pd.to_datetime(x.date)
    x["since_day"] = pd.to_datetime(x.since)
    flow = pd.read_csv(
        DATA / "flow_checked.csv", parse_dates=["period_end", "available_on"]
    )
    flow = flow[flow.available_on <= until].copy()
    assert ((flow.available_on - flow.period_end).dt.days == 61).all()
    assert np.allclose(
        flow.breadth, (flow.initiators - flow.exits) / flow.prior_holders
    )
    # Never carry a stale quarter through a missing release, including Q3 2026.
    maturing = pd.date_range("2000-03-31", until, freq="QE") + pd.Timedelta(61, "D")
    x["available_on"] = maturing[maturing.searchsorted(x.day, side="right") - 1]
    x = x.merge(
        flow[["ticker", "period_end", "available_on", "prior_holders", "breadth"]],
        how="left",
        on=["ticker", "available_on"],
        validate="m:1",
    )
    valid = (x.prior_holders >= 20) & (x.period_end >= x.since_day)
    # V5 identity exclusions remain applicable to fundamentals, even where old
    # price histories are recovered. Corporate actions do not carry an old 13F.
    ex = pd.read_csv(DATA / "roster_exceptions.csv")
    for r in ex.itertuples():
        if r.action == "exclude":
            valid &= ~((x.ticker == r.ticker) & (x.date < r.signal_end_exclusive))
    x["breadth"] = x.breadth.where(valid)
    keys = ["ticker", "cik", "end", "filed", "accel", "accn"]
    first = pd.read_csv(DATA / "quarters.csv", usecols=keys)
    extra = pd.read_csv(DATA / "quarters_extra.csv", usecols=keys)
    assert not set(first.ticker) & set(extra.ticker)
    known = (
        pd.read_csv(DATA / "linked.csv")
        .drop_duplicates("ticker")
        .set_index("ticker")
        .CIK.dropna()
        .astype(int)
        .to_dict()
    )
    known.update(
        {r.ticker: r.roster_cik for r in ex.itertuples() if r.action == "dedupe"}
    )
    assert (first.ticker.map(known) == first.cik).all()
    evidence = pd.read_csv(
        DATA / "mapping_extra.csv",
        usecols=["ticker", "cik", "member_from", "member_until", "confirmed"],
    )
    extra = extra.merge(evidence, on=["ticker", "cik"], how="left", validate="m:1")
    assert extra.confirmed.notna().all()
    f = pd.concat([first, extra], ignore_index=True)
    f = f[f.filed < until].copy()
    f.filed = pd.to_datetime(f.filed)
    f.end = pd.to_datetime(f.end)
    f = f.sort_values(["filed", "end", "ticker", "accn"]).drop_duplicates(
        ["filed", "ticker"], keep="last"
    )
    x = pd.merge_asof(
        x.sort_values(["day", "ticker"]),
        f,
        left_on="day",
        right_on="filed",
        by="ticker",
        allow_exact_matches=False,
    )
    timely = (x.day - x.filed).dt.days.between(1, 125) & (
        x.day - x.end
    ).dt.days.between(1, 180)
    extra_ok = x.confirmed.isna() | (
        (x.date >= x.confirmed)
        & (x.date >= x.member_from)
        & (x.date < x.member_until.fillna("9999"))
    )
    x["accel"] = x.accel.where(timely & extra_ok)
    assert not (x.breadth.notna() & (x.available_on > x.day)).any()
    assert not (x.accel.notna() & (x.filed >= x.day)).any()
    return x.drop(
        columns=["since_day", "day", "cik", "confirmed", "member_from", "member_until"]
    )
