"""Window measures from funded end-of-day equity, including first handling costs."""

import numpy as np
import pandas as pd
from control import neighbors, universe


def metrics(p, first, last, r, result=None):
    a = int(p.ypos[first][0])
    b = int(p.ypos[last][-1]) + 1
    ndays = int((p.dates[b - 1] - p.dates[a]).astype(int))
    yrs = ndays / 365.2425
    assert len(r) == b - a and np.isfinite(r).all() and min(r) > -1
    path = np.cumprod(1 + r)
    if result is not None:
        assert result.lo == a and result.hi == b
        assert np.allclose(path, result.nav, rtol=1.0e-10, atol=1.0e-10)
        trail = np.r_[1.0, np.column_stack([result.before, result.nav]).ravel()]
        fees = np.sum(result.fee / result.before) / yrs
        turnover = np.sum(result.traded) / yrs
        cash = np.mean(result.cash)
    else:
        trail = np.r_[1.0, path]
        fees = turnover = cash = 0.0
    dd = 1 - trail / np.maximum.accumulate(trail)
    months = path[p.ends[(p.ends >= a) & (p.ends < b)] - a]
    assert len(months) == (last - first + 1) * 12
    roll = (
        (months[35:] / np.r_[1.0, months][:-36]) ** (1 / 3) - 1
        if len(months) >= 36
        else np.array([])
    )
    return {
        "cagr": path[-1] ** (1 / yrs) - 1,
        "total": path[-1] - 1,
        "drawdown": dd.max(),
        "annual_vol": r.std(ddof=1) * np.sqrt(252),
        "worst_day": r.min(),
        "turnover": turnover,
        "fees": fees,
        "cash": cash,
        "days": len(r),
        "windows": len(roll),
        "hits": int((roll >= 0.20).sum()),
        "worst_window": roll.min() if len(roll) else None,
        "median_window": np.median(roll) if len(roll) else None,
        "best_window": roll.max() if len(roll) else None,
    }


def yearly(p, first, last, r):
    a, b = p.ypos[first][0], p.ypos[last][-1] + 1
    years = p.years[a:b]
    d = {int(y): np.prod(1 + r[years == y]) - 1 for y in np.unique(years)}
    assert np.isclose(
        np.prod(1 + np.array(list(d.values()))), np.prod(1 + r), rtol=1.0e-10
    )
    return d


def selection(frame, version=8):
    styles, models, _ = universe(version)
    assert set(frame.code) == set(models) and frame.code.is_unique
    raw = (
        frame.set_index("code").cagr - 0.25 * frame.set_index("code").drawdown
    ).to_dict()
    blended = {
        c: 0.5 * v + 0.5 * np.mean([raw[s] for s in neighbors(c, models)])
        for c, v in raw.items()
    }
    winners = {}
    for style in styles:
        codes = sorted(c for c in models if c[0] == style)
        winners[style] = max(codes, key=lambda k: blended[k])
    return raw, blended, winners


def dump(data, path):
    pd.DataFrame(data).to_csv(path, index=False, float_format="%.12g")


def sensitivity(p, name, first, last, cost, haircut):
    from ledger import run

    a = run(p, name, first, last, cost, haircut=haircut, detail=True)
    losses = sum(l == "terminal_loss" for _, _, l, _ in a.exceptions)
    return dict(
        code=name,
        bps=cost,
        haircut=haircut,
        losses=losses,
        stale=a.stale,
        missing_returns=a.missing,
        **metrics(p, first, last, a.ret, a),
    )
