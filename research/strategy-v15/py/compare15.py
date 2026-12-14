"""Two accounting controls on the existing samples. See docs/strategy-attribution-v15.md."""

import os
from contextlib import chdir
from pathlib import Path

import numpy as np
import pandas as pd
from review15 import FAMILIES, HOME

ROOT = HOME / "out"
RATES = ROOT / "cash_proxy.csv"
RESULTS = ROOT / "regime_comparison.csv"


def rebuild_cash():
    """Reconstruct the lagged model input from the original research files."""
    v8 = Path(os.environ.get("V8_HOME", HOME.parent / "strategy-v8-9")).resolve()
    v10 = Path(os.environ.get("V10_HOME", HOME.parent / "strategy-v10")).resolve()
    v12 = Path(os.environ.get("V12_HOME", HOME.parent / "strategy-v12")).resolve()
    with chdir(v8):
        from tape import rf_table

        raw = rf_table()
    months = pd.period_range("1995-01", "2026-12", freq="M")
    series = pd.Series(
        raw.reindex((months - 1).strftime("%Y%m")).to_numpy(),
        index=months.strftime("%Y-%m"),
        name="daily_cash_growth",
    )
    for folder, archive, key in [
        (v10, "resolved", "bills"),
        (v12, "vintage", "interest"),
    ]:
        with np.load(folder / "in" / (archive + ".npz")) as p:
            starts = pd.DatetimeIndex(p["dates"]).strftime("%Y-%m")
            hist = pd.Series(p[key], index=starts)
        assert hist.groupby(level=0).nunique().eq(1).all()
        values = hist.groupby(level=0).first().reindex(series.index)
        # December 2026 uses the previous month-end discount quote (prep10.py).
        if folder == v10:
            assert list(series[series.isna()].index) == ["2026-12"]
            series = series.fillna(values)
        observed = values.dropna()
        np.testing.assert_allclose(
            series.loc[observed.index], observed, atol=1e-14, rtol=0
        )
    assert series.notna().all()
    (series + 1).rename_axis("applies_to").to_csv(RATES, float_format="%.16f")


def simulate(spy, growth, switch, bps):
    """Orders execute after marking existing units. Entries set after-cost weights."""
    cash = 1.0
    units = 0.0
    fee = bps / 1e4
    path = np.empty(len(spy))
    costs = 0.0
    assert len(spy) == len(growth) and 0 in switch
    for k, price in enumerate(spy):
        if k:
            cash *= growth[k]
        position = units * price
        total = cash + position
        if k in switch:
            w = switch[k]
            assert 0 <= w <= 1
            # v = total - fee * |w*v - position|, solved for each direction
            signed = fee if total * w > position else -fee
            after = (total + signed * position) / (1.0 + signed * w)
            new = after * w
            paid = fee * abs(new - position)
            assert abs(total - after - paid) < 1e-11
            costs += paid / total
            cash = after * (1 - w)
            units = new / price
        path[k] = cash + units * price
    return path, costs


def metrics(x, years):
    ret = x / np.r_[1, x[:-1]] - 1
    return {
        "cagr": x[-1] ** (1 / years) - 1,
        "dd": 1 - (x / np.maximum.accumulate(np.maximum(1, x))).min(),
        "vol": ret.std(ddof=1) * np.sqrt(252),
    }


def histories(root=ROOT):
    rates = pd.read_csv(root / RATES.name, index_col=0).daily_cash_growth
    assert rates.index.is_unique and rates.between(0.99, 1.01).all()
    for key, cases in FAMILIES.items():
        for period in cases:
            stem = str(root / key / period)
            equity = pd.read_csv(stem + "_equity.csv.gz", index_col="date")
            orders = pd.read_csv(stem + "_orders.csv")
            assert equity.index.is_unique and equity.index.is_monotonic_increasing
            assert orders.trade.is_unique and orders.trade.is_monotonic_increasing
            assert (orders.trade > orders.signal).all() and orders.bull.dtype == bool
            market = equity.SPY.to_numpy()
            assert market[0] == 1 and np.all(market > 0)
            days = pd.to_datetime(equity.index)
            years = (days[-1] - days[0]).days / 365.2425
            cash = rates.loc[equity.index.str[:7]].to_numpy()
            switches = {}
            side = None
            for order in orders.itertuples():
                if side != order.bull:
                    side = order.bull
                    i = equity.index.get_loc(order.trade)
                    assert i == 0 or equity.index[i - 1] == order.signal
                    switches[i] = 1.0 if side else 0.25
            for bps in (10, 25, 50):
                timing, costs = simulate(market, cash, switches, bps)
                hold, _ = simulate(market, cash, {0: 1.0}, bps)
                np.testing.assert_allclose(hold, market / (1 + bps * 1e-4), rtol=1e-13)
                paths = {
                    "p10": equity["P10_" + str(bps)].to_numpy(),
                    "regime": timing,
                    "spy": hold,
                }
                yield key, period, bps, equity.index, years, len(switches), costs, paths


def compare(root=ROOT):
    for key, period, bps, idx, years, n_trades, costs, paths in histories(root):
        values = {
            f"{name}_{k}": v
            for name, x in paths.items()
            for k, v in metrics(x, years).items()
        }
        yield dict(
            scope=key,
            period=period,
            bps=bps,
            start=idx[0],
            end=idx[-1],
            trades=n_trades,
            fees_fraction_sum=costs,
            **values,
            selection_gap=values["p10_cagr"] - values["regime_cagr"],
            timing_gap=values["regime_cagr"] - values["spy_cagr"],
        )


if __name__ == "__main__":
    import sys

    if "--rebuild-cash" in sys.argv:
        rebuild_cash()
    rows = pd.DataFrame(compare())
    if "--write" in sys.argv:
        rows.to_csv(RESULTS, index=False, float_format="%.13g")
    pd.testing.assert_frame_equal(rows, pd.read_csv(RESULTS), rtol=1e-10, atol=1e-11)
    print("Verified", len(rows), "timing and stock-selection comparisons")
