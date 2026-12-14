"""Start-month sensitivity on locked P10 NAVs. See docs/strategy-horizons-v15.md."""

import sys
from pathlib import Path

import numpy as np
import pandas as pd
from review15 import FAMILIES

ROOT = Path(__file__).resolve().parents[1] / "out"
HORIZONS = (1, 3, 5, 10, 15, 20)
FEE = (10, 25, 50)
TARGET = 0.20
LIMIT = 0.40
FILE = ROOT / "horizons.csv"
DETAIL = ROOT / "horizon_windows.csv.gz"


def original_cases():
    """Read the original net wealth paths and named controls, with no new optimization."""
    for family, labels in FAMILIES.items():
        for period in labels:
            folder = ROOT / family
            eq = pd.read_csv(folder / (period + "_equity.csv.gz"), index_col="date")
            grid = pd.read_csv(folder / (period + "_grid.csv"))
            bench = {"nasdaq": "QQQ", "sp500": "SPY"}.get(
                family, "US" if "US" in eq else "VTI"
            )
            assert grid.loc[grid.bps.eq(0), "code"].iloc[0] == bench
            for fee in FEE:
                ref = grid[grid.bps.eq(fee) & grid.code.eq("P10")]
                assert len(ref) == 1
                yield (
                    family,
                    period,
                    fee,
                    -1,
                    bench,
                    eq[[f"P10_{fee}", bench]],
                    ref.iloc[0],
                )
    grid = pd.read_csv(ROOT / "early/grid.csv")
    for period in ["linked", "first", "later"]:
        eq = pd.read_csv(ROOT / "early" / (period + "_equity.csv.gz"), index_col="date")
        for fee in FEE:
            for recovery in (0, 70, 100):
                col = f"P10_{fee}_{recovery}"
                ref = grid[grid.period.eq(period) & grid.series.eq(col)]
                assert len(ref) == 1
                yield (
                    "early",
                    period,
                    fee,
                    recovery,
                    "US",
                    eq[[col, "US_0_na"]],
                    ref.iloc[0],
                )


def windows(path, years):
    """Consecutive, complete calendar months measured on an ongoing account."""
    assert path.index.is_monotonic_increasing and path.index.is_unique
    assert (path.to_numpy() > 0).all() and np.isfinite(path.to_numpy()).all()
    if path.index[-1] == "2026-12-11":
        path = path.loc[path.index < "2026-12-01"]
    months = pd.to_datetime(path.index).to_period("M")
    assert months.unique().equals(pd.period_range(months[0], months[-1], freq="M"))
    ix = np.r_[0, np.flatnonzero(months[1:] != months[:-1]) + 1, len(months)]
    span = years * 12
    n = len(ix) - span
    if n < 1:
        return None
    wealth = np.vstack([np.ones(2), path.to_numpy()])
    monthly = wealth[ix]
    returns = (monthly[span:] / monthly[:-span]) ** (1 / years) - 1
    # Independently start from adjacent monthly changes, without using endpoints.
    changes = monthly[1:] / monthly[:-1]
    reconstructed = (
        np.lib.stride_tricks.sliding_window_view(changes, span, axis=0).prod(axis=-1)
        ** (1 / years)
        - 1
    )
    np.testing.assert_allclose(returns, reconstructed, rtol=1e-11, atol=1e-13)

    def dd(low, high):
        prices = wealth[low : high + 1, 0]
        return 1 - np.min(prices / np.maximum.accumulate(prices))

    drawdowns = [dd(i, j) for i, j in zip(ix[:-span], ix[span:])]
    return pd.DataFrame(
        {
            "start": path.index[ix[:-span]],
            "end": path.index[ix[span:] - 1],
            "cagr": returns[:, 0],
            "benchmark": returns[:, 1],
            "drawdown": drawdowns,
            "nonoverlapping": np.arange(n) % span == 0,
        }
    )


def evaluate():
    summary = []
    detail = []
    cases = 0
    for family, period, fee, recovery, bench, path, ref in original_cases():
        cases += 1
        for years in HORIZONS:
            key = {
                "scope": family,
                "period": period,
                "bps": fee,
                "recovery_pct": recovery,
                "control": bench,
                "years": years,
            }
            g = windows(path, years)
            if g is None:
                if years == 3:
                    assert not ref.windows
                summary.append({**key, "windows": 0})
                continue
            good = g.cagr.ge(TARGET)
            if years == 3:
                assert len(g) == ref.windows and good.sum() == ref.hits
                assert abs(float(g.cagr.min()) - ref.worst_3y) < 1.0e-9
            worst = g.iloc[g.cagr.argmin()]
            best = g.iloc[g.cagr.argmax()]
            blocks = g.nonoverlapping
            summary.append(
                {
                    **key,
                    "windows": len(g),
                    "hits": int(good.sum()),
                    "hit_share": good.mean(),
                    "both": int((good & g.drawdown.le(LIMIT)).sum()),
                    "losses": int(g.cagr.lt(0).sum()),
                    "beat": int(g.cagr.gt(g.benchmark).sum()),
                    "median": g.cagr.median(),
                    "minimum": worst.cagr,
                    "maximum": best.cagr,
                    "worst_start": worst.start,
                    "worst_end": worst.end,
                    "best_start": best.start,
                    "best_end": best.end,
                    "worst_drawdown": g.drawdown.max(),
                    "blocks": int(blocks.sum()),
                    "block_hits": int(good[blocks].sum()),
                }
            )
            detail.append(g.assign(**key))
    assert cases == 99 and len(summary) == 594
    return pd.DataFrame(summary), pd.concat(detail, ignore_index=True)


def verify(save=False):
    table, detail = evaluate()
    if save:
        table.to_csv(FILE, index=False, float_format="%.14g")
        detail.to_csv(
            DETAIL,
            index=False,
            compression={"method": "gzip", "mtime": 0},
            float_format="%.14g",
        )
    for path, df in [(FILE, table), (DETAIL, detail)]:
        pd.testing.assert_frame_equal(
            df, pd.read_csv(path), rtol=1e-11, atol=1.0e-12, check_dtype=False
        )
    print(
        "Verified",
        len(table),
        "horizon cases,",
        int(table.windows.eq(0).sum()),
        "too short,",
        len(detail),
        "overlapping windows",
    )


if __name__ == "__main__":
    verify("--write" in sys.argv)
