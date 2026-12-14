"""Construct as-of universe and exposures. Future prices are used only for labels."""

from pathlib import Path
import argparse
from revised import add_revisions
import numpy as np
import pandas as pd

SECTORS = "XLB XLE XLF XLI XLK XLP XLU XLV XLY VNQ IYZ".split()
HORIZONS = (5, 21, 63)


def calendar_prices():
    paths = sorted(Path("prices").glob("*.csv.gz"))
    cal = pd.read_csv("prices/SPY.csv.gz", index_col=0, parse_dates=[0]).index
    assert (
        cal.is_monotonic_increasing
        and cal.is_unique
        and cal.max() >= pd.Timestamp("2026-08-03")
    )
    names = [p.name[:-7] for p in paths]
    arr = np.empty((3, len(cal), len(names)))
    for k, p in enumerate(paths):
        z = pd.read_csv(p, index_col=0, parse_dates=[0]).reindex(cal)
        arr[0, :, k] = z.adj_close
        arr[1, :, k] = z.adj_open
        arr[2, :, k] = z.close * z.volume
    arr[:2][arr[:2] <= 0] = np.nan
    arr[2][arr[2] < 0] = np.nan
    return cal, pd.Index(names), arr


def classify(daily, sector, spy):
    # 126 observations, independently demeaned returns in excess of SPY.
    def standard(a):
        r = a - spy[:, None]
        r = r - r.mean(0)
        return r / np.where(r.std(0) > 1e-12, np.linalg.norm(r, axis=0), np.nan)

    return standard(daily).T @ standard(sector)


def memberships():
    hist = pd.read_csv(
        next(Path(".").glob("*Updated*.csv")), index_col="date", parse_dates=["date"]
    )
    assert hist.index.is_monotonic_increasing and hist.index.is_unique

    def members(date):
        s = hist.tickers.asof(date)
        return set(t.strip().replace(".", "-") for t in s.split(","))

    return members


def asof_signals(x, flow, earn):
    x = x.copy()
    # Latest mature quarter even when this ticker is absent from it.
    schedule = pd.date_range("2013-12-31", "2026-06-30", freq="QE") + pd.Timedelta(
        61, "D"
    )
    x["available_on"] = schedule[schedule.searchsorted(x.signal, side="right") - 1]
    x = x.merge(flow, on=["ticker", "available_on"], how="left", validate="m:1")
    x["flow"] = x.breadth.where(
        (x.prior_holders >= 20) & (x.period_end >= x.member_since)
    )
    assert (x.available_on <= x.signal).all()
    earn = earn.sort_values(["filed", "end", "ticker"]).drop_duplicates(
        ["filed", "ticker"], keep="last"
    )
    x = pd.merge_asof(
        x.sort_values(["signal", "ticker"]),
        earn,
        by="ticker",
        left_on="signal",
        right_on="filed",
        allow_exact_matches=False,
    )
    age = (x.signal - x.filed).dt.days
    ok = age.between(1, 125) & (x.signal - x.end).dt.days.between(1, 180)
    x["accel"] = x.accel.where(ok)
    return x


def make_panel(phase):
    members = memberships()
    u = pd.read_csv("universe.csv").drop_duplicates("ticker").set_index("ticker")
    cik = u.CIK.dropna().astype(int).astype(str).to_dict()
    corrections = pd.read_csv("roster_exceptions.csv")
    cik.update(
        {
            r.ticker: str(r.roster_cik)
            for r in corrections.itertuples()
            if r.action == "dedupe"
        }
    )
    intervals = pd.read_csv("universe.csv", parse_dates=["start_date", "end_date"])
    cal, names, (c, o, dollars) = calendar_prices()
    listed = set(names)
    final = members("2026-08-18")  # audit only, not used for ranking or eligibility
    sector = names.get_indexer(SECTORS)
    spy = names.get_loc("SPY")
    assert (
        min(sector) >= 0
        and np.isfinite(c[:, sector]).all()
        and np.isfinite(o[:, spy]).all()
    )
    endpoints = (
        pd.Series(np.arange(len(cal)), index=cal.to_period("M")).groupby(level=0).last()
    )
    last = "2022-12" if phase == "initial" else "2026-07"
    cutoff = endpoints[last] + 1 if phase == "initial" else len(cal) - 1
    # Preceding formation date used only to assess new entries into the strong group.
    panels = []
    for m in pd.period_range("2014-12", last, freq="M"):
        t = endpoints[m - 1]
        j = t + 1
        k = endpoints[m] + 1
        date = cal[t]
        roster = members(date)
        active = intervals[
            (intervals.start_date <= date)
            & (intervals.end_date.isna() | (intervals.end_date > date))
        ]
        assert roster == set(active.ticker)
        excluded = {
            r.ticker
            for r in corrections.itertuples()
            if r.action == "exclude"
            and r.signal_start_inclusive <= str(date.date()) < r.signal_end_exclusive
        }
        tick = sorted((roster & listed) - excluded)
        ids = names.get_indexer(tick)
        adv = dollars[t - 19 : t + 1, ids].mean(0)
        ok = (
            np.isfinite(c[t - 126 : t + 1, ids]).all(0)
            & np.isfinite(c[t - 252, ids])
            & np.isfinite(c[endpoints[m - 2], ids])
            & (adv >= 1e6)
        )
        ids = ids[ok]
        adv = adv[ok]
        d = c[t - 125 : t + 1] / c[t - 126 : t] - 1
        corr = classify(d[:, ids], d[:, sector], d[:, spy])
        cluster = corr.argmax(1)
        strength = c[t - 21, sector] / c[t - 126, sector] - 1
        rank = (
            pd.Series(strength, index=SECTORS).rank(method="first").to_numpy()[cluster]
        )
        rank[~np.isfinite(corr).all(1)] = np.nan
        z = pd.DataFrame(
            dict(
                ticker=names[ids],
                adv=adv,
                mom=c[t - 21, ids] / c[t - 252, ids] - 1,
                volatility=d[:, ids].std(0),
                industry=np.array(SECTORS)[cluster],
                sector=rank,
                correlation=corr.max(1),
            ),
            index=ids,
        )
        z = z[z.sector.notna()].copy()
        z["issuer"] = [cik.get(s, s) for s in z.ticker]
        z = (
            z.sort_values(["adv", "ticker"], ascending=[False, True])
            .drop_duplicates("issuer")
            .sort_values("ticker")
        )
        ids = z.index.to_numpy()
        z = z.reset_index(drop=True)
        z["member_since"] = z.ticker.map(active.set_index("ticker").start_date)
        z.loc[z.ticker == "IR", "member_since"] = pd.Timestamp("2020-03-03")
        z["signal"] = date
        z["month"] = str(m)
        z["roster"] = len(roster)
        z["former"] = len(roster - final)
        z["ex_member"] = ~z.ticker.isin(final)
        z["entry"] = cal[j]
        z["exit"] = cal[k]
        z["session"] = j
        # Only labels below this line.
        z["spy"] = o[k, spy] / o[j, spy] - 1
        z["no_entry"] = ~np.isfinite(o[j, ids])
        z["no_exit"] = ~z.no_entry & ~np.isfinite(o[k, ids])
        z["ret"] = np.where(
            z.no_entry, 0, np.where(z.no_exit, -1, o[k, ids] / o[j, ids] - 1)
        )
        for h in HORIZONS:
            z[f"event{h}"] = (
                o[j + h, ids] / o[j, ids] - o[j + h, spy] / o[j, spy]
                if j + h <= cutoff
                else np.nan
            )
        panels.append(z)
    flow = pd.read_csv(
        "flow/flow_checked.csv", parse_dates=["period_end", "available_on"]
    )
    assert ((flow.available_on - flow.period_end).dt.days == 61).all()
    assert np.allclose(
        flow.breadth, (flow.initiators - flow.exits) / flow.prior_holders
    )
    earn = pd.read_csv(
        "accel/quarters.csv",
        parse_dates=["end", "filed"],
        usecols=["ticker", "filed", "end", "accel", "method", "accn", "cik"],
    )
    assert earn.ticker.map(cik).eq(earn.cik.astype(str)).all()
    x = asof_signals(
        pd.concat(panels, ignore_index=True), flow, earn.drop(columns=["cik"])
    )
    assert (
        not x.duplicated(["month", "ticker"]).any()
        and (x.entry > x.signal).all()
        and (x.exit > x.entry).all()
    )
    assert x.ret.notna().all() and (x.ret >= -1).all()
    return add_revisions(x)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("phase", choices=["initial", "final"])
    args = ap.parse_args()
    x = make_panel(args.phase)
    x.to_csv(
        args.phase + ".csv.gz", index=False, compression={"method": "gzip", "mtime": 0}
    )
    print(args.phase, len(x), x.month.min(), x.month.max())
