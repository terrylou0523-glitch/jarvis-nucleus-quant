"""Common dates, paired circular blocks, centered null and family-wise error reporting."""

import numpy as np
import pandas as pd


def sample(returns, trials=40, repetitions=50000, length=63, seed=20261214):
    logs = np.log1p(returns.to_numpy())
    n, m = logs.shape
    complete, tail = divmod(n, length)
    # The same block starts resample each strategy and benchmark. Include a
    # partial last block so that paired periods have exactly the original length.
    sums = np.vstack([np.zeros(m), np.tile(logs, (2, 1)).cumsum(axis=0)])
    long = sums[length : length + n] - sums[:n]
    short = sums[tail : tail + n] - sums[:n]
    gen = np.random.default_rng(seed)
    years = (
        (pd.Timestamp(returns.index[-1]) - pd.Timestamp(returns.index[0])).days + 1
    ) / 365.2425
    base = logs.sum(axis=0) / years
    agg = np.empty((repetitions, m), dtype=float)
    for lo in range(0, repetitions, 500):
        hi = min(repetitions, lo + 500)
        starts = gen.integers(0, n, size=(hi - lo, complete + 1))
        agg[lo:hi] = (
            long[starts[:, :complete]].sum(axis=1) + short[starts[:, -1]]
        ) / years
    spy = returns.columns.get_loc("SPY")
    qqq = returns.columns.get_loc("QQQ")
    cagr = np.expm1(agg)
    out = []

    def pvalue(t, delta):
        return float((1 + np.sum(t - delta >= delta)) / (1 + len(t)))

    for k, t in enumerate(returns.columns):
        row = {"code": t}
        for label, b in [
            ("cagr", cagr[:, k]),
            ("vs_spy", cagr[:, k] - cagr[:, spy]),
            ("vs_qqq", cagr[:, k] - cagr[:, qqq]),
        ]:
            a = 0.05 / trials / 2
            for suffix, value in zip(
                ["low_corrected", "low", "median", "high", "high_corrected"],
                np.quantile(b, [a, 0.025, 0.5, 0.975, 1 - a]),
            ):
                row[label + "_" + suffix] = value
        for label, series, obs in [
            ("beat_spy", agg[:, k] - agg[:, spy], base[k] - base[spy]),
            ("beat_20", agg[:, k] - np.log(1.20), base[k] - np.log(1.20)),
        ]:
            prob = pvalue(series, obs)
            row[label + "_p"] = prob
            row[label + "_p_adjusted"] = min(1, prob * trials)
        out.append(row)
    return pd.DataFrame(out)
