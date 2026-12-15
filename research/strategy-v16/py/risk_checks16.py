"""Paired fixed length block bootstrap for risk paths, plus gate and exposure audits.
This resamples jointly realized paths. It does not re-optimize or regenerate orders.
"""

import numpy as np
import pandas as pd
from inputs16 import OUT
from risk16 import CODES

SEED = 20261215
BLOCK = 63
N = 10000
MAIN = (
    ("large", "linked"),
    ("large", "later"),
    ("filings", "linked"),
    ("filings", "recent"),
)


def factors(day, preclose, span):
    """Statistics of every circular block. Include both pre- and post-cost NAV."""
    top = low = dd = cur = np.zeros(day.shape)
    for offset in range(span):
        loc = (np.arange(len(day)) + offset) % len(day)
        for x in (preclose[loc], day[loc]):
            step = np.log(x)
            value = cur + step
            top = np.maximum(top, value)
            low = np.minimum(low, value)
            dd = np.maximum(dd, top - value)
        cur = value
    return cur, top, low, dd


def draws(day, before, years, n=N, block=BLOCK, rng=None):
    rng = rng or np.random.default_rng(SEED)
    full = factors(day, before, block)
    count, tail = divmod(len(day), block)
    path = peak = drop = np.zeros((n, day.shape[1]))
    for j in range(count + int(bool(tail))):
        stat = full if j < count else factors(day, before, tail)
        idx = rng.integers(len(day), size=n)
        end, hi, lo, dd = (z[idx] for z in stat)
        drop = np.maximum(np.maximum(drop, dd), peak - (path + lo))
        peak = np.maximum(peak, path + hi)
        path = path + end
    return np.expm1(path / years), -np.expm1(-drop)


def report():
    b = pd.read_csv(OUT / "risk_daily.csv.gz")
    grid = pd.read_csv(OUT / "risk_grid.csv")
    rng = np.random.default_rng(SEED)
    result = []
    for (scope, period), g in b.groupby(["scope", "period"]):

        def matrix(key):
            return g.pivot(index="day", columns="code", values=key)[
                list(CODES)
            ].to_numpy()

        nav = matrix("nav")
        prev = np.vstack([np.ones(len(CODES)), nav[:-1]])
        day = nav / prev
        pre = matrix("before") / prev
        screen = grid[
            (grid.scope == scope)
            & (grid.period == period)
            & (grid.bp == 25)
            & (grid.lag == 0)
            & (grid.recovery == 0.7)
        ]
        x = screen.set_index("code").loc[list(CODES)]
        years = x.years.iloc[0]
        cagr, dd = draws(day, pre, years, rng=rng)
        for i, key in enumerate(CODES):
            row = dict(
                scope=scope,
                period=period,
                code=key,
                days=len(day),
                block=BLOCK,
                iterations=N,
            )
            for metric, values in [("cagr", cagr), ("drawdown", dd)]:
                vals = values[:, i] - values[:, 0]
                row["delta_" + metric] = x[metric].iloc[i] - x[metric].iloc[0]
                for k, v in zip(
                    ("p025", "median", "p975"), np.quantile(vals, [0.025, 0.5, 0.975])
                ):
                    row[metric + "_" + k] = v
            row["less_drawdown"] = (dd[:, i] < dd[:, 0]).mean()
            row["joint_absolute"] = ((cagr[:, i] >= 0.2) & (dd[:, i] < 0.4)).mean()
            row["joint_better"] = (
                (cagr[:, i] > cagr[:, 0]) & (dd[:, i] < dd[:, 0])
            ).mean()
            result.append(row)
    pd.DataFrame(result).to_csv(
        OUT / "risk_blocks.csv", index=False, float_format="%.10g"
    )
    gates = []
    for bp, lag in [(25, 0), (50, 0), (25, 1), (10, 0)]:
        sel = grid[
            (grid.bp == bp) & (grid.lag == lag) & (grid.recovery == 0.7)
        ].set_index(["scope", "period", "code"])
        for k in CODES:

            def pick(key):
                return sel.loc[[(s, t, key) for s, t in MAIN]].droplevel("code")

            x = pick(k)
            ref = pick("B")
            lower = x.drawdown < ref.drawdown
            hit = lower & (x.cagr >= 0.20) & (x.drawdown < 0.40)
            gates.append(
                dict(
                    bp=bp,
                    lag=lag,
                    code=k,
                    lower=int(lower.sum()),
                    min_cagr=x.cagr.min(),
                    max_dd=x.drawdown.max(),
                    joint_count=int(hit.sum()),
                    pass_all=bool(hit.all()),
                )
            )
    pd.DataFrame(gates).to_csv(
        OUT / "risk_gates.csv", index=False, float_format="%.10g"
    )


if __name__ == "__main__":
    report()
