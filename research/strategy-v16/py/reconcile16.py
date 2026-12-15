"""Second accounting pass, with an analytic fee solver independent of ledger.rebalance.
The order stream and confirmed corporate action assumptions are intentionally shared.
"""

from collections import defaultdict
from math import fsum, isfinite

import numpy as np
import pandas as pd
from app.risk_watch import volatility_cap
from inputs16 import OUT, PERIODS, panel
from risk16 import CODES, execute, export, orders, reference_orders

RATE = 0.0025
A = "2026-06-22"
Z = "2026-07-29"


def solve(capital, holding, target, rate=RATE):
    tickers = set(holding) | set(target)
    if not tickers:
        return 0.0
    fee = 0.0
    for _ in range(8):
        signed = total = 0.0
        for k in tickers:
            weight = target.get(k, 0.0)
            held = holding.get(k, 0.0)
            sign = 1 if weight * (capital - fee) >= held else -1
            signed += sign * weight
            total += sign * (weight * capital - held)
        new = rate * total / (1.0 + rate * signed)
        if abs(fee - new) < 1e-13 * max(1.0, capital):
            assert new >= -1.0e-11
            return max(0.0, new)
        fee = new
    raise ArithmeticError("Fee solver did not converge")


def replay(p, plan, days, scope, period, code):
    start = p.days.index(days[0])
    pos = {}
    cash = 1.0
    closed, waiting = {}, {}
    initial = {}
    path = []
    contrib = defaultdict(float)
    costs = {}
    stops = []
    for i, d in enumerate(days):
        h = start + i
        attribution = scope == "filings" and period == "linked" and A < d <= Z
        interest = cash * float(p.bills[h]) if i else 0.0
        cash += interest
        if attribution:
            contrib["Bills"] += interest
        turnover = 0.0
        for k, value in list(pos.items()):
            r = p.returns[h, k]
            r = r if isfinite(r) else 0.0
            name = p.labels[k]
            pos[k] = value * (1 + r)
            if k in initial:
                initial[k] *= 1 + r
            if attribution:
                contrib[name] += value * r
            if p.tradeable[h, k]:
                closed.pop(k, None)
            else:
                closed[k] = closed.get(k, 0) + 1
                if closed[k] >= 20 or i + 1 == len(days):
                    symbol = p.labels[k]
                    last = h - closed.pop(k)
                    proof = p.proof.get((symbol, p.days[last]))
                    rate = 0.70
                    if proof and proof[0] < d and (not proof[1] or proof[2] < d):
                        rate = proof[3]
                    gone = pos.pop(k)
                    if attribution:
                        contrib[name] += gone * (rate - 1)
                    cash += gone * rate * (1 - RATE)
                    turnover += gone * rate
                    waiting.pop(k, None)
                    initial.pop(k, None)
        order = plan.get(h)
        old = dict(pos)
        if order and order.kind == "weights":
            liquid = {j: v for j, v in pos.items() if j not in closed}
            capital = cash + fsum(liquid.values())
            target = {
                j: w for j, w in order.values.items() if w > 0 and p.tradeable[h, j]
            }
            cost = solve(capital, liquid, target)
            after = capital - cost
            cash = after * (1 - fsum(target.values()))
            pos = {j: after * w for j, w in target.items()} | {
                j: pos[j] for j in closed
            }
            turnover += fsum(
                abs(pos.get(j, 0) - liquid.get(j, 0)) for j in set(liquid) | set(target)
            )
            waiting = {j: 1.0 for j in closed if order.values.get(j, 0.0) <= 0}
            for j, f in order.cuts:
                if j in closed:
                    waiting[j] = max(f, waiting.get(j, 0))
        else:
            if order:
                for k, f in order.cuts:
                    if k in pos:
                        waiting[k] = max(f, waiting.get(k, 0.0))
            for k in list(waiting):
                if k not in closed:
                    fraction = waiting.pop(k)
                    v = pos[k] * fraction
                    cash += v * (1 - RATE)
                    turnover += v
                    if fraction >= 1.0:
                        del pos[k]
                    else:
                        pos[k] -= v
        if order:
            for k, fraction in order.cuts:
                if code == "L" and k in initial and k in old:
                    r = p.returns[h, k]
                    filled = k not in pos
                    gross = initial[k]
                    stops.append(
                        dict(
                            scope=scope,
                            period=period,
                            signal=p.days[h - 1],
                            target=d,
                            asset=p.labels[k],
                            filled=filled,
                            at_trigger=gross / (1 + r) - 1
                            if isfinite(r) and r > -1
                            else gross - 1,
                            at_exit=gross - 1 if filled else None,
                            gap=r if filled else None,
                        )
                    )
        initial = {j: initial.get(j, 1.0) for j in pos}
        if attribution:
            contrib["Fees"] -= turnover * RATE
        nav = cash + fsum(pos.values())
        if d == A:
            costs["start"] = nav
        if d == Z:
            costs["end"] = nav
        path.append([nav, cash, turnover, turnover * RATE])
    breakdown = []
    if contrib:
        assert abs(fsum(contrib.values()) - (costs["end"] - costs["start"])) < 1e-10
        breakdown = [
            dict(
                code=code,
                asset=k,
                start=A,
                end=Z,
                contribution=v / costs["start"],
                overall=costs["end"] / costs["start"] - 1,
            )
            for k, v in contrib.items()
        ]
    return np.array(path), stops, breakdown


def main():
    trace = pd.read_csv(OUT / "risk_daily.csv.gz")
    errors = []
    all_stops = []
    decomp = []
    for scope, periods in PERIODS.items():
        p = panel(scope)
        for period, (a, b) in periods.items():
            r = trace[(trace.scope == scope) & (trace.period == period)]
            base, obs = execute(p, a, b, 25, reference_orders(p, period), capture=True)
            for k in CODES:
                actions = orders(p, k, period, base, obs.snapshot)
                cap_errors = []
                if k == "V":
                    for h, order in actions.items():
                        if "vol" in order.why and h >= base.lo + 22:
                            check = volatility_cap(
                                base.nav[h - base.lo - 22 : h - base.lo].tolist()
                            )
                            cap_errors.append(abs(check["multiplier"] - order.scale))
                tab = r[r.code == k]
                path, stops, breakdown = replay(
                    p, actions, tab.day.tolist(), scope, period, k
                )
                expected = tab[["nav", "cash", "turn", "fee"]].to_numpy()
                diff = np.abs(path - expected) / np.maximum(expected[:, 0:1], 1.0e-8)
                err = diff.max()
                assert err < 1.0e-8, (scope, period, k, err)
                assert max(cap_errors, default=0) < 1.0e-7
                errors.append(
                    dict(
                        scope=scope,
                        period=period,
                        code=k,
                        days=len(path),
                        scaled_error=err,
                        multiplier_checks=len(cap_errors),
                        multiplier_error=max(cap_errors, default=0),
                    )
                )
                all_stops.extend(stops)
                decomp.extend(breakdown)
    export(errors, "reconcile.csv")
    export(all_stops, "stop_slippage.csv.gz")
    export(decomp, "crash_attribution.csv")
    print(
        "Matched",
        sum(line["days"] for line in errors),
        "observations in",
        len(errors),
        "paths",
    )


if __name__ == "__main__":
    main()
