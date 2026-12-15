"""P10 risk experiment. The unmodified P10 account is the signal source.
Decide once using close h-1. Mark old units on h, then execute at that close.
"""

from dataclasses import dataclass
from math import isfinite
from types import SimpleNamespace

import numpy as np
import pandas as pd
from inputs16 import OUT, PERIODS, V15, panel
from ledger import rebalance
from sleeves import Fund, performance

CODES = tuple("BCVDLTSX")
COSTS = (10, 25, 50)


@dataclass
class Order:
    kind: str  # target weights or fractions of existing units to sell
    values: dict
    why: str
    scale: float
    cuts: tuple = ()
    reloads: tuple = ()


def execute(p, a, b, bps, plan, *, lag=0, recover=0.70, capture=False):
    """Cash plus marked notionals. Suspensions never produce a sale at the stale mark."""
    lo, hi = int(p.ypos[a][0]), int(p.ypos[b][-1]) + 1
    before, nav, turn, liquid, fee = np.zeros((5, hi - lo))
    book, closed, pending = {}, {}, {}
    cash = 1.0
    rates = bps / 10000.0
    positions = [{}]
    executed = []
    settlements = []
    unfilled = []
    income = pnl = 0.0
    for h in range(lo, hi):
        i = h - lo
        if i:
            interest = cash * float(p.bills[h])
            cash += interest
            income += interest
            for j, v in list(book.items()):
                r = float(p.returns[h, j])
                if isfinite(r):
                    book[j] += v * r
                    pnl += v * r
                if p.tradeable[h, j]:
                    closed.pop(j, None)
                    continue
                last = closed.setdefault(j, h - 1)
                if h - last < 20 and h < hi - 1:
                    continue
                name = p.labels[j]
                note = p.proof.get((name, p.days[last]))
                confirmed = bool(
                    note
                    and note[0] < p.days[h]
                    and (not note[1] or note[2] < p.days[h])
                )
                recovery = note[3] if confirmed else recover
                mark = book.pop(j)
                value = mark * recovery
                cash += value * (1 - rates)
                fee[i] += value * rates
                turn[i] += value
                pnl += value - mark
                pending.pop(j, None)
                closed.pop(j)
                settlements.append((p.days[h], name, p.days[last], confirmed, recovery))
        before[i] = cash + sum(book.values())
        prior = fee[i]
        order = plan.get(h - lag)
        if order and order.kind == "weights":
            weights = {j: w for j, w in order.values.items() if w > 0}
            missing = {j for j in weights if not p.tradeable[h, j]}
            unfilled.extend((p.days[h], p.labels[j]) for j in missing)
            book, cash, paid, volume = rebalance(
                book, cash, weights, set(closed) | missing, bps
            )
            # The normal portfolio processes suspended exits on resumption.
            # Preserve a fraction due if a staged sale is blocked.
            pending = {j: 1.0 for j in closed if j not in weights}
            for j, frac in order.cuts:
                if j in closed:
                    pending[j] = max(pending.get(j, 0), frac)
            fee[i] += paid
            turn[i] += volume
        else:
            if order:
                for j, f in order.values.items():
                    if j in book:
                        pending[j] = max(pending.get(j, 0), f)
            for j in sorted(set(pending) - set(closed)):
                fraction = pending.pop(j)
                amount = book[j] * fraction
                if fraction >= 1:
                    book.pop(j)
                else:
                    book[j] -= amount
                cash += amount * (1 - rates)
                fee[i] += amount * rates
                turn[i] += amount
        nav[i] = cash + sum(book.values())
        assert cash >= -1.0e-10 and nav[i] > 0
        assert abs(before[i] - nav[i] - fee[i] + prior) < 1.0e-9 * max(nav[i], 1)
        liquid[i] = cash
        if capture:
            positions.append({j: x / nav[i] for j, x in book.items()})
        if order:
            assert lo <= h - lag < hi and h - lag - 1 < h
            executed.append(
                dict(
                    signal=p.days[h - lag - 1],
                    day=p.days[h],
                    kind=order.kind,
                    reason=order.why,
                    scale=order.scale,
                    stock_exposure=sum(x for j, x in book.items() if j != p.spy)
                    / nav[i],
                    turn=turn[i] / before[i],
                    cost=fee[i] / before[i],
                    cuts=len(order.cuts),
                    restores=len(order.reloads),
                    trimmed=" ".join(p.labels[j] for j, f in order.cuts if f < 1),
                    exited=" ".join(p.labels[j] for j, f in order.cuts if f >= 1),
                )
            )
    assert abs(1.0 + income + pnl - fee.sum() - nav[-1]) < 1.0e-8 * max(nav[-1], 1.0)
    return Fund(lo, hi, before, nav, turn, liquid, fee, {}), SimpleNamespace(
        snapshot=positions, log=executed, claims=settlements, missed=unfilled
    )


def reference_orders(p, period):
    return {
        h: Order(
            "weights",
            dict.fromkeys(r["names"], 0.10 if r["bull"] else 0.25),
            "month" if r["bull"] else "defence",
            1.0,
        )
        for h, r in p.orders[period].items()
    }


def account_controls(shadow):
    r = pd.Series(shadow.ret)
    sigma = (r.rolling(21).std() * np.sqrt(252)).to_numpy()
    x = pd.Series(np.r_[1.0, shadow.nav])
    decline = 1 - x / x.rolling(126, min_periods=1).max()
    return np.r_[np.nan, sigma], decline.to_numpy()


def stage(dd, prev):
    if dd >= 0.18:
        return 0.25
    if dd >= 0.10:
        return min(0.5, prev)
    if dd <= 0.05:
        return 1.0
    return prev


def position(method, previous, relative, high):
    """Fraction still allowed on a current holding after the close."""
    if method == "L" and relative <= 0.92:
        return 0.0
    if method == "T" and relative <= 0.85 * high:
        return 0.0
    if method in ("S", "X"):
        if relative <= 0.80 * high:
            return 0.0
        if relative <= 0.88 * high:
            return min(0.5, previous)
    return previous


def orders(p, code, period, base, snap):
    """Build a day-ahead plan without looking at the execution return."""
    regular = reference_orders(p, period)
    if code == "B":
        return regular
    vol, loss = account_controls(base)
    risk = volcap = 1.0
    plan = {}
    stocks = {}
    bull = False
    for h in range(base.lo, base.hi):
        i = h - base.lo
        month = h in p.groups
        old = regular.get(h)
        if month:
            bull = p.groups[h]["bull"]
        if not bull:
            stocks.clear()
            if old:
                plan[h] = old
            if code in ("D", "X"):
                risk = stage(loss[i], risk)
            continue
        reset = old is not None
        why = ["month"] if old else []
        if code in ("V", "X") and (p.weeks[h] != p.weeks[h - 1] or month):
            volcap = max(0.25, min(1.0, 0.20 / vol[i])) if vol[i] > 0 else 1.0
            reset = True
            why.append("vol")
        if code in ("D", "X"):
            new = stage(loss[i], risk)
            if new != risk:
                reset = True
                why.append("cut" if new < risk else "restore")
            risk = new
        cap = 0.75 if code == "C" else min(risk, volcap)
        # A scheduled month-end change uses the public month's target.
        # At any other rescale use only last close's shadow weights.
        weights = old.values if old else snap[i]
        assert p.spy not in weights
        cuts = {}
        recover = []
        running = {}
        for j in weights:
            if j not in stocks or j not in snap[i]:
                running[j] = (1.0, 1.0, 1.0, h)
                continue
            z, hi, prior, start = stocks[j]
            if h - 1 > start:
                r = p.returns[h - 1, j]
                if isfinite(r):
                    z *= 1 + r
                hi = max(z, hi)
            allowed = position(code, prior, z, hi) if p.tradeable[h - 1, j] else prior
            if allowed < prior:
                cuts[j] = 1.0 - allowed / prior
            elif month and prior < 1.0:
                z = hi = allowed = 1.0
                start = h
                recover.append(j)
            running[j] = (z, hi, allowed, start)
        stocks = running
        if cuts:
            why.append("stop")
        if recover:
            reset = True
            why.append("resume")
        if reset:
            goal = {
                j: w * cap * stocks[j][2]
                for j, w in weights.items()
                if stocks[j][2] > 0
            }
            plan[h] = Order(
                "weights", goal, "+".join(why), cap, tuple(cuts.items()), tuple(recover)
            )
        elif cuts:
            plan[h] = Order("fraction", cuts, "stop", cap, tuple(cuts.items()))
    return plan


def rolling(p, f):
    ends = p.ends[(p.ends >= f.lo) & (p.ends < f.hi)] - f.lo
    if p.incomplete and f.hi == len(p.days):
        ends = ends[:-1]
    records = []
    for j in range(35, len(ends)):
        a = 0 if j == 35 else ends[j - 36] + 1
        b = ends[j] + 1
        start = f.nav[a - 1] if a else 1.0
        path = np.r_[start, np.column_stack([f.before[a:b], f.nav[a:b]]).ravel()]
        cagr = (path[-1] / path[0]) ** (1 / 3) - 1
        dd = (1 - path / np.maximum.accumulate(path)).max()
        records.append(
            dict(
                start=p.days[f.lo + a],
                end=p.days[f.lo + b - 1],
                cagr=cagr,
                drawdown=dd,
                joint=bool(cagr >= 0.20 and dd < 0.40),
            )
        )
    return records


def stats(p, x, logs):
    r = performance(p, x)
    changes = sum(
        1
        for rec in logs.log
        if rec["reason"] not in ("defence", "month") and rec["turn"] > 1.0e-9
    )
    trading_days = int((x.flow > 1.0e-9).sum())
    held = x.nav - x.cash
    return {
        **r,
        "trading_days": trading_days,
        "control_days": changes,
        "cuts": sum(z["cuts"] for z in logs.log),
        "restores": sum(z["restores"] for z in logs.log),
        "claims": len(logs.claims),
        "unconfirmed": sum(not z[3] for z in logs.claims),
        "blocked": len(logs.missed),
        "min_invested": (held / x.nav).min(),
        "joint": bool(r["cagr"] >= 0.2 and r["drawdown"] < 0.4),
    }


def export(rows, filename):
    pd.DataFrame(rows).to_csv(OUT / filename, index=False, float_format="%.13g")


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    record = []
    paths = []
    log = []
    windows = []
    claims = []
    annual = []
    monthly = []
    for scope, periods in PERIODS.items():
        p = panel(scope)
        for period, (a, b) in periods.items():
            pair = {"scope": scope, "period": period}
            prev = pd.read_csv(V15 / scope / (period + "_equity.csv.gz"))
            for bp in COSTS:
                base, ref = execute(
                    p, a, b, bp, reference_orders(p, period), capture=True
                )
                original = prev[
                    "P10_" + str(bp) + ("_70" if scope == "early" else "")
                ].to_numpy()
                error = np.max(np.abs(base.nav / original - 1))
                assert error < 1e-8, (scope, period, bp, error)
                for code in CODES:
                    plan = orders(p, code, period, base, ref.snapshot)
                    cases = [(0, 0.7)]
                    if bp == 25:
                        cases.append((1, 0.7))
                        if scope == "early":
                            cases.extend([(0, 0.0), (0, 1.0)])
                    for lag, rate in cases:
                        f, s = execute(p, a, b, bp, plan, lag=lag, recover=rate)
                        info = dict(**pair, code=code, bp=bp, lag=lag, recovery=rate)
                        line = stats(p, f, s)
                        primary = bp == 25 and lag == 0 and rate == 0.70
                        if primary:
                            w = rolling(p, f)
                            assert len(w) == line["windows"]
                            line["joint_3y"] = sum(t["joint"] for t in w)
                            series = pd.DataFrame(
                                dict(
                                    day=p.days[f.lo : f.hi],
                                    nav=f.nav,
                                    before=f.before,
                                    fee=f.trade_fee,
                                    turn=f.flow,
                                    cash=f.cash,
                                )
                            )
                            for k, v in {**pair, "code": code}.items():
                                series[k] = v
                            paths.append(series)
                            windows.extend({**pair, "code": code, **x} for x in w)
                            log.extend({**pair, "code": code, **x} for x in s.log)
                            for year, g in series.groupby(series.day.str[:4]):
                                j = g.index[0]
                                prior = f.nav[j - 1] if j else 1.0
                                z = np.r_[
                                    prior, np.column_stack([g.before, g.nav]).ravel()
                                ]
                                annual.append(
                                    {
                                        **pair,
                                        "code": code,
                                        "year": year,
                                        "ret": z[-1] / prior - 1,
                                        "dd": (1 - z / np.maximum.accumulate(z)).max(),
                                    }
                                )
                            for month, g in series.groupby(series.day.str[:7]):
                                j = g.index[0]
                                monthly.append(
                                    {
                                        **pair,
                                        "code": code,
                                        "month": month,
                                        "nav": g.nav.iloc[-1],
                                        "ret": g.nav.iloc[-1]
                                        / (f.nav[j - 1] if j else 1.0)
                                        - 1,
                                    }
                                )
                        if bp == 25 and rate == 0.70:
                            claims.extend(
                                dict(
                                    **info,
                                    day=z[0],
                                    asset=z[1],
                                    last=z[2],
                                    verified=z[3],
                                    gross=z[4],
                                )
                                for z in s.claims
                            )
                        record.append({**info, **line, "base_error": error})
            print(scope, period, "complete", len(record), flush=True)
    export(record, "risk_grid.csv")
    export(windows, "risk_windows.csv.gz")
    export(log, "risk_log.csv.gz")
    export(claims, "risk_claims.csv")
    export(annual, "risk_years.csv")
    export(monthly, "risk_months.csv.gz")
    export(pd.concat(paths, ignore_index=True), "risk_daily.csv.gz")


if __name__ == "__main__":
    main()
