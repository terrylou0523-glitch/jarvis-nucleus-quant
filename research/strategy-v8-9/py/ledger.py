"""Close-to-close self-financing simulation. No orders submitted."""

from dataclasses import dataclass
from math import isfinite

import numpy as np
from control import ALL, EXT_ALL


@dataclass
class Result:
    lo: int
    hi: int
    before: np.ndarray
    nav: np.ndarray
    ret: np.ndarray
    fee: np.ndarray
    traded: np.ndarray
    cash: np.ndarray
    bull: np.ndarray
    schedule: dict
    ledger: list
    exceptions: list
    pnl: dict
    interest: float
    stale: int
    missing: int


def choose(code, row, held, was_bull):
    s = ALL[code]
    bull = s.guard == "N" or row[s.guard]
    if not bull:
        return {i: 0.25 / 12 for i in row["ranks"]["safe"]}, False
    order = row["ranks"][s.style + str(s.scope)]
    kept = [i for i in order[: 2 * s.count] if was_bull and i in held]
    selected = (kept + [i for i in order if i not in kept])[: s.count]
    return {i: 1.0 / s.count for i in selected}, True


def rebalance(holdings, cash, weights, blocked, bp):
    assert min(weights.values(), default=0) >= 0 and sum(weights.values()) <= 1 + 1e-10
    liquid = {i: v for i, v in holdings.items() if i not in blocked}
    frozen = {i: v for i, v in holdings.items() if i in blocked}
    shares = {i: w for i, w in weights.items() if i not in blocked and w > 0}
    wealth = sum(liquid.values()) + cash
    tickers = sorted(liquid.keys() | shares.keys())
    rate = bp / 10000.0
    fee = 0.0
    for _ in range(14):
        want = {i: w * (wealth - fee) for i, w in shares.items()}
        traded = sum(abs(want.get(i, 0) - liquid.get(i, 0)) for i in tickers)
        if abs(traded * rate - fee) < 1.0e-13 * max(1.0, wealth):
            break
        fee = traded * rate
    assert abs(traded * rate - fee) < 1.0e-12 * max(1.0, wealth)
    cash = wealth - sum(want.values()) - fee
    assert cash >= -1e-10 * max(1.0, wealth)
    return frozen | want, max(cash, 0.0), fee, traded


def run(
    p,
    model,
    first,
    last,
    cost=25,
    delay=0,
    haircut=1.0,
    zero_rates=False,
    detail=False,
    exclude=None,
    fixed=None,
):
    start = int(p.ypos[first][0])
    end = int(p.ypos[last][-1]) + 1
    assert cost >= 0 and 0 <= haircut <= 1 and delay in (0, 1)
    n = end - start
    pre, nav, fee, turn, cashleft = np.zeros((5, n))
    regimes = np.zeros(n, dtype=bool)
    orders = {}
    portfolio = {}
    cash = 1.0
    pending = set()
    frozen_days = {}
    orders_later = {}
    log = []
    events = []
    pnl = {}
    interest = 0.0
    bull = False
    stale_days = unknown = 0

    def record(t, amount):
        if detail:
            pnl[t] = pnl.get(t, 0.0) + amount

    def note(i, t, label, value=0.0):
        if detail:
            events.append((p.days[i], int(p.ids[t]), label, float(value)))

    slate = []
    prev_state = None
    for k, i in enumerate(range(start, end)):
        # At this point the simulator has not read today's returns or liquidity.
        row = p.signals.get(i)
        order = None
        if row is not None:
            code = model[int(p.years[i])] if isinstance(model, dict) else model
        if fixed is not None:
            order = fixed.get(i)
        elif p.version == 9:
            setup = EXT_ALL[code]
            state = bool(p.guards[setup.guard][i])
            if row is not None:
                ranking = row["ranks"][setup.style + str(setup.scope)]
                keep = [t for t in ranking[: 2 * setup.count] if t in portfolio]
                slate = (keep + [t for t in ranking if t not in keep])[: setup.count]
            if row is not None or prev_state != state:
                order = (
                    {t: (1.0 if state else 0.25) / setup.count for t in slate},
                    state,
                )
                prev_state = state
        elif row is not None:
            order = choose(code, row, portfolio, bull)
        if order is not None:
            weights, state = order
            if exclude is not None:
                weights = {t: w for t, w in weights.items() if t != exclude}
            orders[i] = (weights, state)
            orders_later[i + delay] = (i, weights, state, code)
        traded_today = amount_fee = 0.0
        locked = set()
        if k > 0:
            if not zero_rates:
                add = cash * p.bills[i]
                interest += add
                cash += add
            for t, v in list(portfolio.items()):
                price_return = float(p.returns[i, t])
                if isfinite(price_return):
                    delta = v * price_return
                    portfolio[t] = v + delta
                    record(t, delta)
                else:
                    unknown += 1
                    note(i, t, "missing_return", v)
                if p.tradeable[i, t]:
                    frozen_days.pop(t, None)
                else:
                    stale_days += 1
                    d = frozen_days[t] = frozen_days.get(t, 0) + 1
                    if d >= 20 or i == end - 1:
                        value = portfolio.pop(t)
                        cash += value * (1 - haircut)
                        pending.discard(t)
                        frozen_days.pop(t, None)
                        record(t, -haircut * value)
                        note(i, t, "terminal_loss", haircut * value)
                    else:
                        locked.add(t)
                        if d == 1:
                            note(i, t, "locked", portfolio[t])
        pre[k] = cash + sum(portfolio.values())
        if i in orders_later:
            s, target, bull, code = orders_later.pop(i)
            missing = {t for t in target if not p.tradeable[i, t]}
            for t in sorted(missing - portfolio.keys()):
                note(i, t, "unfilled", target[t])
            portfolio, cash, amount_fee, traded_today = rebalance(
                portfolio, cash, target, missing | locked, cost
            )
            pending = locked - target.keys()
            if detail:
                log.append(
                    (
                        p.signals[s]["signal"] if s in p.signals else p.days[s - 1],
                        p.days[i],
                        code,
                        bull,
                        dict(target),
                        dict(portfolio),
                        cash,
                        traded_today,
                        amount_fee,
                    )
                )
        elif pending - locked:
            for t in sorted(pending - locked):
                v = portfolio.pop(t)
                amount_fee += v * cost / 10000
                traded_today += v
                cash += v * (1 - cost / 10000)
                note(i, t, "delayed_sale", v)
            pending.intersection_update(locked)
        regimes[k] = bull
        nav[k] = cash + sum(portfolio.values())
        assert (
            cash >= 0
            and nav[k] > 0
            and abs(nav[k] + amount_fee - pre[k]) < 1e-9 * max(1, pre[k])
        )
        fee[k] = amount_fee
        turn[k] = traded_today / pre[k]
        cashleft[k] = cash / nav[k]
    ret = nav / np.r_[1, nav[:-1]] - 1
    if detail:
        assert abs(1 + sum(pnl.values()) + interest - fee.sum() - nav[-1]) < 1e-8 * max(
            nav[-1], 1.0
        )
    return Result(
        start,
        end,
        pre,
        nav,
        ret,
        fee,
        turn,
        cashleft,
        regimes,
        orders,
        log,
        events,
        pnl,
        interest,
        stale_days,
        unknown,
    )
