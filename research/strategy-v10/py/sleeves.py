"""Two separately funded accounts, with fixed start capital and no inter-account transfers."""

from dataclasses import dataclass

import numpy as np
from evaluate import tag
from inference import consistent
from ledger import run
from payout import adjusted, dates_of_drawdown

CODE = "ML12J"
COSTS = (10, 25)
LABELS = ["A100", "B100", "S100", "A90", "B90", "S90"]
NOMINEE = "S90"


@dataclass
class Fund:
    lo: int
    hi: int
    before: np.ndarray
    nav: np.ndarray
    flow: np.ndarray
    cash: np.ndarray
    trade_fee: np.ndarray
    pnl: dict

    @property
    def ret(self):
        return self.nav / np.r_[1.0, self.nav[:-1]] - 1


def portfolio(z):
    return Fund(
        z.lo, z.hi, z.before, z.nav, z.traded * z.before, z.cash * z.nav, z.fee, z.pnl
    )


def mean_fund(a, b):
    assert a.lo == b.lo and a.hi == b.hi
    return Fund(
        a.lo,
        a.hi,
        *[
            (getattr(a, k) + getattr(b, k)) * 0.5
            for k in ("before", "nav", "flow", "cash", "trade_fee")
        ],
        {
            k: (a.pnl.get(k, 0) + b.pnl.get(k, 0)) * 0.5
            for k in a.pnl.keys() | b.pnl.keys()
        },
    )


def scaled(schedule, budget):
    assert budget in (0.90, 1.0)
    return {
        i: ({k: budget * w for k, w in goals.items()}, state)
        for i, (goals, state) in schedule.items()
    }


def execute(p, first, last, code, bp, notes, orders, fallback, **opts):
    assert code[0] in "ABS"
    budget = float(code[1:]) / 100.0
    weights = scaled(orders, budget)
    results = []
    receipts = []
    for j in (0, 1):
        if (code[0] == "A" and j) or (code[0] == "B" and not j):
            continue
        z, log = adjusted(
            p,
            CODE,
            first,
            last,
            bp,
            notes,
            fallback=fallback,
            fixed=weights,
            delay=j,
            **opts,
        )
        results.append(portfolio(z))
        receipts.extend(dict(row, sleeve=j + 1) for row in log)
    return (mean_fund(*results) if len(results) == 2 else results[0]), receipts


def all_six(p, first, last, bp, notes, fallback=0.7):
    orders = run(p, CODE, first, last, bp, haircut=0).schedule
    funds = {}
    logs = {}
    for name in LABELS:
        if name.startswith("S"):
            a, b = "A" + name[1:], "B" + name[1:]
            funds[name] = mean_fund(funds[a], funds[b])
            logs[name] = logs[a] + logs[b]
        else:
            funds[name], logs[name] = execute(
                p, first, last, name, bp, notes, orders, fallback
            )
    return funds, logs, orders


def performance(p, x):
    l, h = x.lo, x.hi
    dates = p.dates[l:h]
    days = (dates[-1] - dates[0]).astype(int)
    years = days / 365.2425
    assert days > 0 and np.all(x.nav > 0) and np.all(np.isfinite(x.ret))
    path = np.r_[1.0, np.column_stack([x.before, x.nav]).ravel()]
    dd = 1 - path / np.maximum.accumulate(path)
    use = p.ends[(p.ends >= l) & (p.ends < h)] - l
    if getattr(p, "incomplete", False) and h == len(p.days):
        use = use[:-1]
    m = x.nav[use]
    roll = (
        (m[35:] / np.r_[1.0, m][:-36]) ** (1 / 3) - 1 if len(m) >= 36 else np.array([])
    )
    return dict(
        start=p.days[l],
        end=p.days[h - 1],
        days=len(dates),
        years=years,
        cagr=x.nav[-1] ** (1 / years) - 1,
        total=x.nav[-1] - 1,
        drawdown=dd.max(),
        vol=x.ret.std(ddof=1) * np.sqrt(252),
        worst_day=x.ret.min(),
        turnover=np.sum(x.flow / x.before) / years,
        rebalance_fees=np.sum(x.trade_fee / x.before) / years,
        cash=np.mean(x.cash / x.nav),
        windows=len(roll),
        hits=int((roll >= 0.20).sum()),
        worst_3y=np.min(roll) if len(roll) else None,
        median_3y=np.median(roll) if len(roll) else None,
        best_3y=np.max(roll) if len(roll) else None,
        **dates_of_drawdown(p, x),
    )


def bench(p, k, first, last):
    r = p.baseline(k, first, last)
    if r is None:
        return None
    eq = np.cumprod(1 + r)
    return Fund(
        int(p.ypos[first][0]),
        int(p.ypos[last][-1]) + 1,
        eq,
        eq,
        *[np.zeros_like(eq) for _ in range(3)],
        {},
    )


def by_year(p, fund):
    mask = p.years[fund.lo : fund.hi]
    return {
        int(y): float(np.prod(1 + fund.ret[mask == y]) - 1) for y in np.unique(mask)
    }


def robustness(p, first, last, code, bp, notes, orders, gen, market, fallback=0.7):
    x = gen[code]
    top = max(x.pnl, key=x.pnl.get)
    excluded, _ = execute(
        p, first, last, code, bp, notes, orders, fallback, exclude=top
    )
    zero, _ = execute(
        p, first, last, code, bp, notes, orders, fallback, zero_rates=True
    )
    best = consistent(by_year(p, x), by_year(p, market))
    rest = best["other_total"] + 1
    return dict(
        largest=p.labels[top] if hasattr(p, "labels") else tag(p.ids[top]),
        drop_top=performance(p, excluded)["cagr"],
        zero_rates=performance(p, zero)["cagr"],
        ex_best_geometric=rest ** (1 / (best["periods"] - 1)) - 1
        if best["periods"] > 1 and not getattr(p, "incomplete", False)
        else None,
        **best,
    )
