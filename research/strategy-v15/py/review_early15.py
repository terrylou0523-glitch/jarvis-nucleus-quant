"""Recheck the 39 pre-1995 stress paths from published after-cost values."""

from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1] / "out" / "early"
COSTS = [10, 25, 50]
CASES = [0, 70, 100]
PERIODS = {"linked": (1970, 1994), "first": (1970, 1979), "later": (1980, 1994)}


def verify(folder=ROOT):
    grid = pd.read_csv(folder / "grid.csv")
    cov = pd.read_csv(folder / "coverage.csv")
    annual = pd.read_csv(folder / "annual.csv")
    orders = pd.read_csv(folder / "orders.csv")
    assumed = pd.read_csv(folder / "assumptions.csv")
    checks = pd.read_csv(folder / "exit_checks.csv")
    assert len(cov) == 300 and cov.signal.is_unique and (cov.signal < cov.trade).all()
    assert (
        cov.trade.str[:7].tolist()
        == pd.period_range("1970-01", "1994-12", freq="M").astype(str).tolist()
    )
    assert cov.rank_same.all() and cov.scope.eq(500).all()
    assert (
        (cov.ranked <= cov.eligible)
        & (cov.eligible <= cov.valid)
        & (cov.valid <= cov.scope)
        & (cov.scope <= cov.seen)
    ).all()
    assert not grid.duplicated(["period", "series"]).any()
    assert len(grid) == 39 and grid.period.isin(PERIODS).all()
    assert (
        len(annual) == 650 and not annual.duplicated(["period", "series", "year"]).any()
    )
    assert (orders.trade > orders.signal).all() and orders.trade.isin(cov.trade).all()
    assert (orders.signal == orders.trade.map(cov.set_index("trade").signal)).all()
    assert (orders.bull == orders.trade.map(cov.set_index("trade").bull)).all()
    assert orders.loc[~orders.bull, "target"].eq("US").all()
    assert orders.loc[~orders.bull, "exposure"].eq(0.25).all()
    assert orders.loc[orders.bull, "names"].le(10).all()
    assert assumed.verified.eq(False).all() and assumed.gross.eq(0.70).all()
    assert assumed.days.eq(20).all() and assumed.day.gt(assumed.last_session).all()
    assert checks.asset.is_unique and set(checks.asset) == set(
        assumed[assumed.period.eq("linked")].asset
    )
    assert (
        checks.tail_rows.eq(1).all()
        and checks[["tail_prices", "tail_returns", "later_other"]].eq(0).all().all()
    )
    assert checks.implied_if_unique.notna().eq(checks.candidates.eq(1)).all()
    paths = (
        {"US_0_na"}
        | {f"switch_{b}_na" for b in COSTS}
        | {f"P10_{b}_{x}" for b in COSTS for x in CASES}
    )
    errors = []
    for period, (start, end) in PERIODS.items():
        case = grid[grid.period.eq(period)]
        data = pd.read_csv(folder / (period + "_equity.csv.gz"), index_col="date")
        assert data.index.is_monotonic_increasing and data.index.is_unique
        assert set(data) == set(case.series) == paths
        assert np.isfinite(data.to_numpy()).all() and data.min().min() > 0
        dates = pd.to_datetime(data.index)
        years = (dates[-1] - dates[0]).days / 365.2425
        assert dates[0].year == start and dates[-1].year == end
        assert list(data.groupby(data.index.str[:7]).head(1).index) == [
            t for t in cov.trade if start <= int(t[:4]) <= end
        ]
        events = assumed[assumed.period.eq(period)]
        idx = dates.get_indexer(pd.to_datetime(events.day))
        before = dates.get_indexer(pd.to_datetime(events.last_session))
        assert ((idx - before) == events.days.to_numpy()).all() and (before >= 0).all()
        for q in case.itertuples():
            assert (
                q.start == data.index[0]
                and q.end == data.index[-1]
                and q.days == len(data)
            )
            x = data[q.series]
            net = x.to_numpy()
            daily = net / np.r_[1.0, net[:-1]] - 1
            annual_net = x.groupby(dates.year).last().to_numpy()
            y = annual_net / np.r_[1.0, annual_net[:-1]] - 1
            m = x.groupby(data.index.str[:7]).last().to_numpy()
            roll = (m[35:] / np.r_[1.0, m][:-36]) ** (1 / 3) - 1
            cagr = net[-1] ** (1 / years) - 1
            dd = 1.0 - np.min(net / np.maximum.accumulate(np.maximum(net, 1.0)))
            # Published primary accounting records before- and after-fee daily marks.
            assert -1.0e-10 <= q.drawdown - dd <= q.bps / 1.0e4 * 2 + 1.0e-10
            np.testing.assert_allclose(
                [
                    years,
                    cagr,
                    daily.min(),
                    daily.std(ddof=1) * np.sqrt(252),
                    roll.min(),
                    np.median(roll),
                    roll.max(),
                ],
                [
                    q.years,
                    q.cagr,
                    q.worst_day,
                    q.vol,
                    q.worst_3y,
                    q.median_3y,
                    q.best_3y,
                ],
                rtol=0,
                atol=1.0e-11,
            )
            assert q.windows == len(roll) and q.hits == np.sum(roll >= 0.2)
            subset = annual[annual.series.eq(q.series) & annual.period.eq(period)]
            assert subset.year.tolist() == list(range(start, end + 1))
            np.testing.assert_allclose(y, subset.ret.to_numpy(), rtol=0, atol=1.0e-11)
            if start <= 1987 <= end:
                assert (
                    abs(q.crash_19871019 - daily[data.index.get_loc("1987-10-19")])
                    < 1.0e-11
                )
            if q.code == "P10":
                assert q.replication_error < 1.0e-8 and q.claims == len(events)
            errors.append(abs(q.cagr - cagr))
    return grid, max(errors)


if __name__ == "__main__":
    table, error = verify()
    print("Early stress paths", len(table), "maximum CAGR error", error)
