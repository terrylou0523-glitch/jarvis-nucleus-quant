"""Exploratory implementation test: can a 25% reserve justify waiting?
No optimization, no monthly reset between the two independently compounding legs.
"""

import numpy as np
import pandas as pd
from app.reversal import episodes
from inputs16 import OUT, panel
from source16 import ABROAD, HOLDOUT, USA, load


def short_bill():
    table = {}
    for s in ("large", "filings"):
        p = panel(s)
        for d, v in zip(p.days, p.bills, strict=True):
            if d in table:
                assert table[d] == v
            table[d] = v
    return pd.Series(table).sort_index()


def replay(x, bills, entries, kind, bp):
    rate = bp / 10000
    stock_target = 0.75 if kind != "hold" else 1.0
    market = x.to_numpy()
    riskless = bills.loc[x.index].to_numpy()
    assert len(riskless) == len(x) == len(bills.loc[x.index[0] : x.index[-1]])
    core = stock_target * market / market[0] / (1 + rate)
    reserve = np.empty(len(x))
    initial = 1 - stock_target
    floating = initial
    due = None
    orders = 0
    aligned = set(entries)
    total_cost = stock_target * rate / (1 + rate)
    active = []
    for i, d in enumerate(x.index):
        if i:
            floating *= (
                market[i] / market[i - 1] if due is not None else 1 + riskless[i]
            )
        trade = d in aligned and i + 1 < len(x)
        if due is not None and i == due:
            if trade:
                due = i + 63
                orders += 1
            else:
                total_cost += floating * rate
                floating *= 1 - rate
                due = None
        elif trade and due is None:
            floating /= 1 + rate
            total_cost += floating * rate
            due = i + 63
            orders += 1
        active.append(due is not None)
        reserve[i] = floating
    value = core + reserve
    cost = rate * (core[-1] + reserve[-1] * int(active[-1]))
    total_cost += cost
    path = np.r_[1.0, value, value[-1] - cost]
    assert path.min() > 0
    years = (pd.Timestamp(x.index[-1]) - pd.Timestamp(x.index[0])).days / 365.2425
    risk = np.array(active, dtype=bool)
    exposure = (core + reserve * risk) / value
    return dict(
        rule=kind,
        bp=bp,
        start=x.index[0],
        end=x.index[-1],
        years=years,
        cagr=path[-1] ** (1 / years) - 1,
        drawdown=(1 - path / np.maximum.accumulate(path)).max(),
        final=path[-1],
        cost_per_initial=total_cost,
        avg_exposure=exposure.mean(),
        cycles=orders,
        time_active=risk.mean(),
        sleeve_end=reserve[-1] / value[-1],
    )


def main():
    rates = short_bill()
    rows = []
    for pool, names in [("us", USA), ("overseas", ABROAD), ("additional", HOLDOUT)]:
        for sym in names:
            p = load(sym)[0].loc[: rates.index[-1]]
            ev = episodes(p.tolist())[0]
            for period, start in [
                ("full", p.index[252]),
                ("from2010", max(p.index[252], "2010-01-01")),
            ]:
                q = p.loc[start:]
                for bp in (25, 50):
                    for k in ["hold", "idle", "dip", "bounce", "confirm"]:
                        entries = [
                            p.index[e.marks[k][0] + 1]
                            for e in ev
                            if k in e.marks and e.marks[k][0] + 1 < len(p)
                        ]
                        rows.append(
                            dict(
                                period=period,
                                pool=pool,
                                symbol=sym,
                                **replay(q, rates, entries, k, bp),
                            )
                        )
    d = pd.DataFrame(rows)
    d.to_csv(OUT / "reserve.csv", index=False, float_format="%.11g")
    x = d.set_index(["period", "pool", "symbol", "bp", "rule"])
    rows = []
    for key, cut in x.groupby(["period", "pool", "bp"]):
        for k in ["hold", "idle", "dip", "bounce", "confirm"]:
            view = cut.xs(k, level="rule")
            base = cut.xs("idle", level="rule")
            rows.append(
                dict(
                    period=key[0],
                    pool=key[1],
                    bp=key[2],
                    rule=k,
                    n=len(view),
                    median_cagr=view.cagr.median(),
                    median_dd=view.drawdown.median(),
                    median_exposure=view.avg_exposure.median(),
                    median_cycles=view.cycles.median(),
                    improved_return=int((view.cagr > base.cagr).sum()),
                    reduced_dd=int((view.drawdown < base.drawdown).sum()),
                    both=int(
                        (
                            (view.drawdown < base.drawdown) & (view.cagr > base.cagr)
                        ).sum()
                    ),
                )
            )
    out = pd.DataFrame(rows)
    out.to_csv(OUT / "reserve_summary.csv", index=False, float_format="%.10g")
    print(
        out.query('period=="full" and bp==25')[
            [
                "pool",
                "rule",
                "median_cagr",
                "median_dd",
                "median_exposure",
                "improved_return",
                "reduced_dd",
                "both",
            ]
        ]
        .round(4)
        .to_string(index=False)
    )


if __name__ == "__main__":
    main()
