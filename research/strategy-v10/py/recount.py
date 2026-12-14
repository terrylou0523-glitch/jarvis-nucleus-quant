"""Independently track units, prices, fees and timing from the original instructions."""

import os

import numpy as np
import pandas as pd
from evaluate import tag
from history10 import evaluate
from market import Tape
from payout import register
from prep10 import HERE, V8
from scipy.optimize import brentq
from transfer import NPORT, SP, YEAR, Panel, registered


def integrate(p, first, last, bp, registry, orders=None):
    # The first execution calendar drives the portfolio to retain next month.
    delay = int(orders is not None)
    schedule = {} if orders is None else orders
    lo = int(p.ypos[first][0])
    hi = int(p.ypos[last][-1]) + 1
    prices = {}
    units = {}
    illiquid = {}
    liquidate = set()
    u = 1.0
    current = False
    wealth = []
    pre = []
    fees = 0.0
    redemptions = 0
    for h in range(lo, hi):
        if not delay and h in p.signals:
            row = p.signals[h]
            assert row["signal"] < p.days[h] == row["trade"]
            bull = bool(row["J"])
            if bull:
                order = list(row["ranks"]["M500"])
                keep = [t for t in order[:24] if t in units] if current else []
                new = (keep + [t for t in order if t not in keep])[:12]
            else:
                new = list(row["ranks"]["safe"])
            assert len(set(new)) == len(new) == 12
            schedule[h] = dict.fromkeys(new, 0.075 if bull else 0.01875)
            current = bull
        if h != lo:
            u *= 1 + float(p.bills[h])
            for t in list(units):
                r = p.returns[h, t]
                if np.isfinite(r):
                    prices[t] *= 1 + float(r)
                if p.tradeable[h, t]:
                    illiquid.pop(t, None)
                elif h - illiquid.setdefault(t, h) == 19 or h == hi - 1:
                    b = registry.get(tag(p.ids[t]))
                    assert (
                        b is not None
                        and b.evidence == "filings"
                        and b.evidence_by < p.days[h]
                    )
                    if b.ratio:
                        assert b.quote_by < p.days[h]
                    proceeds = units.pop(t) * prices.pop(t) * b.gross_recovery
                    fees += proceeds * bp / 10000
                    u += proceeds * (1 - bp / 10000)
                    del illiquid[t]
                    liquidate.discard(t)
                    redemptions += 1
        old = {t: q * prices[t] for t, q in units.items()}
        pre.append(sum(old.values()) + u)
        if h - delay in schedule:
            target = schedule[h - delay]
            valid = {t: v for t, v in target.items() if p.tradeable[h, t]}
            book = {t: s for t, s in old.items() if t not in illiquid}
            capital = sum(book.values()) + u
            all_items = sorted(book.keys() | valid.keys())

            def commission(nav, keys=all_items, prior=book, weights=valid):
                return (
                    bp
                    / 1e4
                    * sum(
                        abs(nav * weights.get(s, 0.0) - prior.get(s, 0.0)) for s in keys
                    )
                )

            net = (
                brentq(
                    lambda amount, c=capital, f=commission: amount + f(amount) - c,
                    0.0,
                    capital,
                    xtol=1e-15,
                    rtol=1e-14,
                )
                if capital
                else 0.0
            )
            fees += commission(net)
            u = net * (1.0 - sum(valid.values()))
            for t in book.keys() - valid.keys():
                del units[t], prices[t]
            for t, w in valid.items():
                units[t] = net * w / prices.setdefault(t, 1.0)
            liquidate = set(illiquid) - target.keys()
        else:
            for t in liquidate - illiquid.keys():
                fees += old[t] * bp / 10000
                u += old[t] * (1 - bp / 10000)
                del units[t], prices[t]
            liquidate.intersection_update(illiquid.keys())
        assert u >= -1e-12
        wealth.append(u + sum(q * prices[t] for t, q in units.items()))
    return np.array(wealth), np.array(pre), schedule, fees, redemptions


def audit(universe, period, p, first, last, regs):
    z = HERE / "out" / universe
    dt = pd.read_csv(z / (period + "_equity.csv.gz"))
    decisions = pd.read_csv(z / (period + "_orders.csv"))
    grid = pd.read_csv(z / (period + "_grid.csv"))
    assert dt.date.tolist() == p.days[p.ypos[first][0] : p.ypos[last][-1] + 1]
    results = []
    for bp in [10, 25]:
        a, pre1, orders, c1, n1 = integrate(p, first, last, bp, regs)
        b, pre2, _, c2, n2 = integrate(p, first, last, bp, regs, orders)
        avg = (a + b) / 2.0
        for t, row in zip(orders, decisions.itertuples(), strict=True):
            assert " ".join(str(p.labels[x]) for x in orders[t]) == row.ranked
            assert (
                p.signals[t]["signal"] == row.signal
                and row.signal < row.first
                and (not t or p.days[t - 1] == row.signal)
                and p.days[t] == row.first
                and p.days[t + 1] == row.second
            )
            assert np.isclose(sum(orders[t].values()), row.target_s90)
        for name, trial, prev, f, n in [
            ("A90", a, pre1, c1, n1),
            ("B90", b, pre2, c2, n2),
            ("S90", avg, (pre1 + pre2) / 2, (c1 + c2) / 2, n1 + n2),
        ]:
            err = abs(dt[name + "_" + str(bp)].to_numpy() - trial)
            assert err.max() < 1e-7
            score = grid[grid.bps.eq(bp) & grid.code.eq(name)].iloc[0]
            w = np.r_[1.0, np.column_stack((prev, trial)).ravel()]
            dd = np.max(1 - w / np.maximum.accumulate(w))
            assert abs(dd - score.drawdown) < 1e-8
            assert abs(trial[-1] ** (1.0 / score.years) - 1.0 - score.cagr) < 1e-8
            results.append(
                {
                    "universe": universe,
                    "period": period,
                    "code": name,
                    "bps": bp,
                    "days": len(err),
                    "months": len(orders),
                    "payments": n,
                    "all_fees": f,
                    "max_error": err.max(),
                    "drawdown_error": abs(dd - score.drawdown),
                }
            )
    return results


def limited():
    for u in [SP, NPORT]:
        p = Panel(u, record=False, limited=True)
        regs = registered(p)
        refs = ["SPY", "VTI", "QQQ"]
        table = evaluate(
            p,
            YEAR[u],
            2026,
            "limited",
            u,
            regs,
            0.7,
            "SPY" if u == SP else "VTI",
            refs,
            pre=True,
        )
        if table.unknown.max() > 0:
            for f, side in [(0.0, "lost"), (1.0, "flat")]:
                evaluate(
                    p,
                    YEAR[u],
                    2026,
                    "limited_" + side,
                    u,
                    regs,
                    f,
                    "SPY" if u == SP else "VTI",
                    refs,
                    pre=True,
                )


def main():
    out = []
    limited()
    for universe in [SP, NPORT, "history"]:
        if universe == "history":
            os.chdir(V8)
            p = Tape(1995, 2024, version=8)
            p.labels = [tag(t) for t in p.ids]
            regs = register()
            periods = [
                ("first", 1995, 2005),
                ("later", 2006, 2024),
                ("linked", 1995, 2024),
            ]
        else:
            p = Panel(universe, False)
            regs = registered(p)
            periods = [("linked", YEAR[universe], 2026), ("recent", 2025, 2026)]
        for period, a, b in periods:
            actual = audit(universe, period, p, a, b, regs)
            print(
                universe,
                period,
                len(actual),
                max(r["max_error"] for r in actual),
                flush=True,
            )
            out.extend(actual)
    pd.DataFrame(out).to_csv(HERE / "out/replay.csv", index=False, float_format="%.12g")


if __name__ == "__main__":
    main()
