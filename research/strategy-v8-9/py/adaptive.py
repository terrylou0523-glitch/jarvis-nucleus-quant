"""V9. Walk forward over formation months, appending an IC only after that month's forecast is immutable."""

import sys
from collections import deque
from functools import lru_cache

import numpy as np
import pandas as pd
from control import FEATURES, mapping, sha, signals_dir
from screen import price_rows
from tape import history, index_trail, read

MORE = ["NumEarnIncrease", "GP", "ResidualMomentum"]
FACTORS = [
    "momentum",
    "long",
    "near",
    "EarningsSurprise",
    "RevenueSurprise",
    "roaq",
    "NumEarnIncrease",
    "acceleration",
    "dip",
    "REV6",
    "IndMom",
    "DelBreadth",
    "GP",
    "ResidualMomentum",
]


@lru_cache(maxsize=5)
def characteristics(y):
    z = read(f"select * from 'in/extended/y={y}/*.parquet'")
    assert not z.duplicated(["id", "ym"]).any()
    return {
        int(ym): sub.set_index("id")[FEATURES + MORE]
        .astype(float)
        .replace([np.inf, -np.inf], np.nan)
        for ym, sub in z.groupby("ym")
    }


def get(dt):
    return characteristics(dt.year)[dt.year * 100 + dt.month]


def fundamentals(month, extra):
    m = pd.Period(month, "M")
    a = m - 1 - extra
    b = m - 3 - extra
    assert b < a < m
    x = get(a).drop(columns="DelBreadth").copy()
    x["acceleration"] = x.roaq - get(a - 12).roaq
    x = x.join(get(b).DelBreadth, how="outer")
    return x, [a.year * 100 + a.month, b.year * 100 + b.month]


def basis(base, marks, scope):
    df = base.loc[base.cap_rank <= scope].join(marks)
    z = df[
        ["m63", "m126", "m252", "l126", "l252", "near", "dip", "acceleration"]
        + FEATURES
        + MORE
    ].rank(pct=True, method="average")
    z["momentum"] = (z.m63 + z.m126 + z.m252) / 3
    z["long"] = (z.l126 + z.l252) / 2
    return df, z[FACTORS]


def correlation(x, returns):
    # Rank each factor and the label within that factor's nonmissing observations.
    r = np.asarray(returns, dtype=float)
    assert len(r) == len(x) and np.all(np.isfinite(r))
    y = pd.DataFrame(
        np.broadcast_to(r[:, None], x.shape), index=x.index, columns=x.columns
    ).where(x.notna())
    count = y.count()
    ax = x.rank(method="average")
    ay = y.rank(method="average")
    ax -= ax.mean()
    ay -= ay.mean()
    norm = np.sqrt(ax.pow(2).sum() * ay.pow(2).sum())
    return (
        ((ax * ay).sum() / norm)
        .where((count >= 100) & (norm > 0))
        .to_numpy(dtype=float)
    )


def calibration(records, cutoff):
    assert len(records) <= 60
    if records:
        assert all(
            d < cutoff and key < pd.Period(cutoff[:7], "M") - 1 for key, d, _ in records
        )
        ar = np.asarray([v for _, _, v in records], dtype=float)
        n = np.sum(np.isfinite(ar), 0)
        mean = np.nansum(ar, 0) / np.maximum(n, 1)
        alpha = np.where(n >= 24, mean, 0.0)
    else:
        alpha = np.zeros(len(FACTORS))
    w = np.maximum(0.0, alpha + 0.02)
    if w.sum() <= 0:
        w[:] = 1.0
    return w / w.sum()


def update_ic(prior, asset_ids, r, p, end):
    start, base = prior
    assert end > start >= 0
    slots = np.searchsorted(asset_ids, base.index.to_numpy())
    assert (asset_ids[slots] == base.index.to_numpy()).all()
    gross = np.nanprod(1.0 + r[start + 1 : end + 1, slots].astype(float), axis=0) - 1
    payoff = np.where(
        p[start, slots] > 0, np.where(p[end, slots] > 0, gross, -1.0), 0.0
    )
    return correlation(base, payoff)


def score(x, z, weights, scope):
    S = (z.EarningsSurprise + z.RevenueSurprise) / 2
    stable = (x.m126 > 0) & x.above
    valid = stable & (x.roaq > 0) & ~x.flagged
    mandatory = [
        "momentum",
        "long",
        "near",
        "roaq",
        "EarningsSurprise",
        "RevenueSurprise",
    ]
    dyn = pd.Series(z[FACTORS].fillna(0.5).to_numpy() @ weights, index=z.index)
    scores = {
        "E": ((2 * z.momentum + 2 * S + z.roaq) / 5).where(stable),
        "A": (
            (2 * z.momentum + 2 * S + z.roaq + z.NumEarnIncrease + z.acceleration) / 7
        ).where(valid),
        "R": (
            (
                2 * z.long
                + z.REV6
                + z.IndMom
                + z.EarningsSurprise
                + z.RevenueSurprise
                + z.roaq
                + z.near
            )
            / 8
        ).where(valid & (x.REV6 > 0)),
        "D": ((2 * z.long + 2 * S + z.roaq + z.acceleration + 2 * z.dip) / 8).where(
            valid
        ),
        "Z": dyn.where(valid & z[mandatory].notna().all(axis=1)),
    }
    ranks = {}
    counts = {
        "eligible_" + str(scope): len(x),
        "flagged_" + str(scope): int(x.flagged.sum()),
    }
    for style, values in scores.items():
        real = values.dropna().round(12).sort_values(ascending=False, kind="stable")
        key = style + str(scope)
        counts[key] = len(real)
        ranks[key] = (
            [int(i) for i in real.index[:24]] if style != "E" or len(real) >= 50 else []
        )
    return ranks, counts


def build(start, last, extra=0):
    assert 1980 <= start <= last <= 2024
    dest = signals_dir(9, extra)
    dest.mkdir(parents=True, exist_ok=True)
    prior = {}
    records = {s: deque(maxlen=60) for s in [500, 2500]}
    hashes = {}
    for year in range(max(1976, start - 6), last + 1):
        dates, ids, r, p, shares = history(year)
        mo = dates.astype("datetime64[M]")
        months = np.flatnonzero(
            (mo[1:] != mo[:-1])
            & (dates[1:].astype("datetime64[Y]").astype(int) + 1970 == year)
        )
        assert len(months) == 12
        trail = index_trail("GSPC", dates)
        sma = pd.Series(trail).rolling(200).mean().to_numpy()
        trend = (
            pd.Series(
                np.where(
                    trail > 1.01 * sma, 1.0, np.where(trail <= 0.99 * sma, 0.0, np.nan)
                )
            )
            .ffill()
            .to_numpy()
        )
        output = []
        for i in months:
            t = str(dates[i])
            month = t[:7]
            b, n = price_rows(
                ids, r[i - 251 : i + 1], p[i - 19 : i + 1], shares[i], 2500
            )
            u = np.searchsorted(ids, b.index.to_numpy())
            a = r[i - 125 : i + 1, u].astype(float)
            b["dip"] = -(np.prod(1.0 + a[-5:], axis=0) - 1)
            b["flagged"] = (
                (np.nanmax(a, axis=0) >= 0.12)
                & (
                    np.nanstd(a[-20:], axis=0, ddof=1)
                    < 0.5 * np.nanstd(a, axis=0, ddof=1)
                )
            ) | ((np.nanmax(a[-21:], axis=0) >= 0.15) & (b.near >= 0.95))
            marks, source = fundamentals(month, extra)
            result = {}
            counts = {}
            fitted = {}
            asof = None
            for scope, obs in records.items():
                df, z = basis(b, marks, scope)
                weights = calibration(obs, t)
                if obs:
                    asof = obs[-1][1]
                order, sizes = score(df, z, weights, scope)
                result.update(order)
                counts.update(sizes)
                fitted[str(scope)] = weights.tolist()
                # Later labels may only enter NEXT month's forecast, never today's.
                if scope in prior:
                    key, start_session, factors = prior[scope]
                    first = int(np.searchsorted(dates, start_session))
                    assert (
                        dates[first] == start_session
                        and key == pd.Period(month, "M") - 1
                    )
                    ic = update_ic((first, factors), ids, r, p, i + 1)
                    obs.append((key, str(dates[i + 1]), ic))
                prior[scope] = (pd.Period(month, "M"), dates[i + 1], z)
            if year >= start:
                assert asof and asof < t
                output.append(
                    {
                        "signal": t,
                        "trade": str(dates[i + 1]),
                        "J": bool(trend[i]),
                        "above": float(b.above.mean()),
                        "counts": counts,
                        "population": int(np.isfinite(p[i]).sum()),
                        "capitalized": n,
                        "ranks": result,
                        "reference": source,
                        "learned": fitted,
                        "last_label": asof,
                    }
                )
        if year >= start:
            path = dest / f"{year}.json"
            mapping(path, output)
            hashes[str(year)] = sha(path)
            print(
                year,
                output[0]["last_label"],
                output[0]["counts"]["Z500"],
                output[0]["counts"]["Z2500"],
                flush=True,
            )
    return hashes


if __name__ == "__main__":
    build(*(int(q) for q in sys.argv[1:]))
