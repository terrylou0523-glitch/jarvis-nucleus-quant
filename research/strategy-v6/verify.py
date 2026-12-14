"""Independent unit ledger and quote-free consistency checks for model outputs."""

import numpy as np
import pandas as pd
from config import GROWTH, MODELS, OUT, SECTORS, START, TRAIN_END
from execution import records, run, stats
from panel import Prices
from scipy.optimize import brentq
from scipy.stats import rankdata


def independent_choices(p, code, year, until=2019):
    # For ETF families, compute ranks directly from dated raw arrays, without the signal table.
    g, v, n, guard = MODELS[code]
    assert g in ("D", "E")
    names = SECTORS if g == "D" else GROWTH
    close = pd.DataFrame(p.c, index=p.dates, columns=p.names)
    liq = pd.DataFrame(p.turn, index=p.dates, columns=p.names)
    spy = close["SPY"]
    rel = spy / spy.rolling(200).mean()
    bulls = pd.Series(
        np.select([rel > 1.01, rel <= 0.99], [1.0, 0.0], default=np.nan), index=p.dates
    ).ffill()
    bonds = close.IEF > close.IEF.rolling(100).mean()
    targets = {}
    held = set()
    for now in p.starts:
        if not year <= p.year[now] <= until:
            continue
        i = now - 1
        assert guard == "J"
        if not bulls.iloc[i]:
            target = {"SPY": 0.25}
            if bonds.iloc[i]:
                target["IEF"] = 0.75
        else:
            aset = sorted(
                t
                for t in names
                if liq[t].iloc[now - 20 : now].mean() >= 1e6
                and liq[t].iloc[now - 20 : now].count() >= 18
                and close[t].iloc[now - 252 : now].count() >= 240
                and close[t].iloc[[i, i - 21, i - 63, i - 126, i - 252]].notna().all()
            )
            if g == "E" and v == 2:
                aset = [
                    t for t in aset if close[t].iloc[[i - 504, i - 756]].notna().all()
                ]
            a = close[aset]

            def rank(x):
                return rankdata(x, method="average")

            if v == 1:
                score = sum(rank(a.iloc[i] / a.iloc[i - k]) for k in [63, 126, 252])
            elif g == "D":
                score = (
                    sum(rank(a.iloc[i - 21] / a.iloc[i - k]) for k in (252, 126))
                    + rank(a.iloc[i] / a.iloc[now - 252 : now].max())
                    + rank(-a.iloc[now - 64 : now].pct_change(fill_method=None).std())
                )
            else:
                score = sum(rank(a.iloc[i] / a.iloc[i - k]) for k in [252, 504, 756])
            ordered = [t for _, t in sorted(zip(-score, aset))]
            picks = sorted(
                ordered,
                key=lambda t: (
                    not (t in held and ordered.index(t) < 2 * n),
                    ordered.index(t),
                ),
            )[:n]
            target = {t: 1 / n for t in picks}
        targets[p.dates[now]] = target
        held = set(target)
    return targets


def replay(p, report, stop, expected=None):
    """Use share units, a bracketed fee root and a separate price loop.
    The production ledger uses dollar marks and fixed point iteration.
    No portfolio return, simulator weights or wealth level is needed to replay orders."""
    targets = {r["open"]: r["target"] for r in report.trades}
    if expected is not None:
        assert targets == expected
    prices = {t: (p.o[:, j], p.c[:, j]) for j, t in enumerate(p.names)}
    fees = report.frame.fees
    ratio = np.divide(
        fees.to_numpy(),
        report.frame.turnover.to_numpy(),
        out=np.zeros(len(fees)),
        where=report.frame.turnover.to_numpy() > 1e-10,
    )
    cost = np.max(ratio)
    assert abs(cost - round(cost, 4)) < 1e-10
    cost = round(float(cost), 4)
    start = int(np.searchsorted(p.dates, report.frame.index[0]))
    shares = {}
    cash = 1.0
    path = []
    last = {}
    pending = set()
    settle = records(stop)
    for k, day in enumerate(report.frame.index):
        i = k + start
        if k > 0:
            days = (
                np.datetime64(str(day)) - np.datetime64(str(p.dates[i - 1]))
            ) / np.timedelta64(1, "D")
            rate = p.rates[i - 2]
            cash *= 1 + days * rate / (360 - 91 * rate)
        lost = set()
        fixed = {}
        pos = {}
        conv = 0.0
        for t, q in shares.items():
            x = prices[t][0][i]
            if not np.isfinite(x):
                if t in settle and day == settle[t]["date"]:
                    conv += q * prices[t][1][last[t]] * settle[t]["gross"]
                    lost.add(t)
                elif i - last[t] >= 20 or k + 1 == len(report.frame):
                    lost.add(t)
                else:
                    fixed[t] = q
            else:
                pos[t] = x * q
        stale = sum(q * prices[t][1][last[t]] for t, q in fixed.items())
        pending.difference_update(lost)
        opening = stale + sum(pos.values()) + cash + conv
        cash += conv * (1 - cost)
        if day in targets:
            goal = targets[day]
            weights = {t: w for t, w in goal.items() if np.isfinite(prices[t][0][i])}
            pending = set(fixed) - set(goal)
            free = sum(pos.values()) + cash

            def zero(final):
                churn = sum(
                    abs(pos.get(t, 0) - final * weights.get(t, 0))
                    for t in set(weights) | set(pos)
                )
                return final + cost * churn - free

            free_net = brentq(zero, 0.0, free, xtol=1e-14) if free > 0 else 0.0
            shares = fixed | {
                t: free_net * w / prices[t][0][i] for t, w in weights.items()
            }
            cash = free_net * (1 - sum(weights.values()))
        else:
            shares = {t: q for t, q in shares.items() if t not in lost}
            for t in sorted(pending & set(pos)):
                cash += pos[t] * (1 - cost)
                del shares[t]
                pending.remove(t)
        cost_mark = stale + cash
        closing = stale + cash
        for t, q in shares.items():
            if t in fixed:
                continue
            last[t] = i
            cost_mark += q * prices[t][0][i]
            closing += q * prices[t][1][i]
        path.append([opening, cost_mark, closing])
    marks = np.asarray(path)
    ledger = report.frame[["pre", "post", "close"]].to_numpy()
    err = float(abs(marks - ledger).max())
    assert np.allclose(marks, ledger, rtol=1e-9, atol=1e-10), (
        err,
        str(report.frame.index[np.abs(marks - ledger).max(axis=1).argmax()]),
    )
    nav = pd.Series(marks.ravel())
    dd = float((1 - nav / nav.cummax()).max())
    assert abs(stats(report.frame)["drawdown"] - dd) < 1e-9
    return err


def checks(p, names, start, stop):
    results = []
    for code in names:
        yr = start if start else START[code[0]]
        independent = None
        if code in MODELS and code[0] in ("D", "E") and code.endswith("J"):
            independent = independent_choices(p, code, yr, stop)
        for bps in (10, 25):
            z = run(p, code, yr, stop, bps, debug=True)
            error = replay(p, z, stop, independent)
            assert all(r["signal"] < r["open"] for r in z.trades)
            results.append(
                (code, bps, len(z.frame), len(z.trades), independent is not None, error)
            )
    return pd.DataFrame(
        results,
        columns="code bps sessions decisions second_ranking maximum_nav_difference".split(),
    )


if __name__ == "__main__":
    import json

    x = Prices(TRAIN_END).prepare()
    codes = list(
        json.loads((OUT / "training/lock.json").read_text())["choices"]["2020"].values()
    )
    rows = checks(x, codes, None, 2019)
    print(rows.to_string(index=False))
    rows.to_csv(OUT / "check_train.csv", index=False)
