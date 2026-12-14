"""Circular block resampling on the same market dates, keeping comparisons paired."""

import numpy as np
import pandas as pd


def bootstrap(x, years, reps=50000, block=63, seed=20261214):
    logs = np.log1p(x.to_numpy())
    n, m = logs.shape
    assert n > block and np.isfinite(logs).all()
    b, r = divmod(n, block)
    sums = np.vstack((np.zeros(m), np.tile(logs, (2, 1)).cumsum(0)))
    full = sums[block : block + n] - sums[:n]
    part = sums[r : r + n] - sums[:n]
    g = np.random.default_rng(seed)
    observed = logs.sum(0) / years
    simulations = np.empty((reps, m))
    for lo in range(0, reps, 400):
        hi = min(reps, lo + 400)
        positions = g.integers(0, n, size=(hi - lo, b + 1))
        simulations[lo:hi] = (
            full[positions[:, :b]].sum(1) + part[positions[:, -1]]
        ) / years
    us = x.columns.get_loc("US")
    ans = []
    for j, name in enumerate(x.columns):
        if name in ("US", "SPY", "QQQ"):
            continue
        a = {"code": name, "repetitions": reps, "length": block}
        v = np.expm1(simulations[:, j])
        for label, values in [
            ("return", v),
            ("excess", v - np.expm1(simulations[:, us])),
        ]:
            for t, z in zip(
                ("low", "median", "high"),
                np.quantile(values, [0.025, 0.50, 0.975]),
                strict=True,
            ):
                a[label + "_" + t] = z
        for label, raw, samp in [
            (
                "excess",
                observed[j] - observed[us],
                simulations[:, j] - simulations[:, us],
            ),
            ("target", observed[j] - np.log(1.2), simulations[:, j] - np.log(1.2)),
        ]:
            # Center resampled mean differentials at the null, one-sided upper tail.
            p = (1 + np.sum(samp - raw >= raw)) / (reps + 1)
            a[label + "_p"] = p
            for trials in [60, 100, 120, 160]:
                a[f"{label}_p{trials}"] = min(1, p * trials)
        ans.append(a)
    return pd.DataFrame(ans)


def consistent(ret, base):
    assert ret.keys() == base.keys()
    diff = {t: v - base[t] for t, v in ret.items()}
    best = max(diff, key=diff.get)
    wins = sum(v > 0 for v in diff.values())
    omit = np.prod([1 + v for t, v in ret.items() if t != best]) - 1
    market = np.prod([1 + v for t, v in base.items() if t != best]) - 1
    return {
        "wins": wins,
        "periods": len(diff),
        "highest_year": best,
        "other_total": omit,
        "other_us": market,
        "majority": 2 * wins > len(diff),
        "omit_best": omit > market,
    }
