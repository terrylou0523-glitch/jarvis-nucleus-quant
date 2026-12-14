"""Long-only, next-open self-financing ledger with costs, quote gaps and cash actions."""

from dataclasses import dataclass

import numpy as np
import pandas as pd
from config import DATA, MODELS
from rules import weights


def rebalance(values, cash, target, cost, blocked):
    """Calculate self-funded trades. Missing positions stay frozen, unfilled slots stay cash."""
    assert all(w >= 0 for w in target.values()) and sum(target.values()) <= 1 + 1e-12
    free = {t: v for t, v in values.items() if t not in blocked}
    fixed = {t: v for t, v in values.items() if t in blocked}
    budget = cash + sum(free.values())
    w = {t: k for t, k in target.items() if t not in blocked and k > 0}
    names = sorted(free.keys() | w.keys())
    fee = 0.0
    for _ in range(10):
        holdings = {t: k * (budget - fee) for t, k in w.items()}
        gross = sum(abs(holdings.get(t, 0) - free.get(t, 0)) for t in names)
        if abs(fee - cost * gross) < 1e-14 * max(1.0, budget):
            break
        fee = cost * gross
    cash = budget - sum(holdings.values()) - fee
    assert cash >= -1e-11 * max(1, budget) and abs(fee - cost * gross) < 1e-11 * max(
        1, budget
    )
    return fixed | holdings, max(0.0, cash), gross, fee


@dataclass
class Result:
    frame: pd.DataFrame
    trades: list
    events: list
    contrib: dict


def records(stop):
    files = ["training"] + (["validation"] if stop > 2019 else [])
    z = pd.concat(
        [pd.read_csv(DATA / f"settlements_{name}.csv") for name in files],
        ignore_index=True,
    )
    assert z.asset.is_unique and (z.gross > 0).all()
    assert (
        (z["date"] > z["last"])
        & (z.source.str.startswith("https://www.sec.gov/Archives/"))
    ).all()
    return {
        r.asset: dict(last=r.last, date=r.date, gross=float(r.gross))
        for r in z.itertuples()
        if int(r.date[:4]) <= stop
    }


def run(
    p,
    code,
    begin,
    stop,
    bps,
    delay=0,
    excluded=None,
    settlements=None,
    debug=False,
    fixed=None,
):
    """Simulate through stop year close. A mapping changes the code at each January signal."""
    if settlements is None:
        settlements = records(stop)
    cost = bps / 10000
    a = int(np.searchsorted(p.year, begin))
    b = int(np.searchsorted(p.year, stop, side="right"))
    assert a > 0 and a < b and p.year[a] == begin and p.year[b - 1] == stop
    values = {}
    cash = 1.0
    last = {}
    pw = {}
    pending = set()
    rows = []
    events = []
    trades = []
    contrib = {}
    state = None
    queue = {}

    def log(t, profit):
        contrib[t] = contrib.get(t, 0.0) + profit

    for i in range(a, b):
        year = int(p.year[i])
        day = p.dates[i]
        setup = code[year] if isinstance(code, dict) else code
        incumbent = tuple(values)
        decision = i - 1
        first = i == a
        month = first or p.months[i] != p.months[i - 1]
        # Previously known holdings accrue the overnight return. A security that stops trading is
        # never sold at a stale quote. Verified settlement releases it on the scheduled date.
        if i > a:
            cash *= 1 + p.interest[i - 1]
        fee = turn = 0.0
        conversion = 0.0
        stale = set()
        for t in list(values):
            j = p.index[t]
            quote = p.o[i, j]
            if np.isfinite(quote):
                before = values[t]
                values[t] *= quote / p.c[last[t], j]
                log(t, values[t] - before)
            else:
                info = settlements.get(t)
                if info and info["date"] == day:
                    assert p.dates[last[t]] == info["last"]
                    amount = values[t] * info["gross"]
                    cash += amount * (1 - cost)
                    conversion += amount
                    log(t, amount - values[t])
                    events.append((day, t, "settle", info["gross"]))
                    values.pop(t)
                    pending.discard(t)
                elif i - last[t] >= 20 or i == b - 1:
                    events.append((day, t, "writeoff", values[t]))
                    log(t, -values[t])
                    values.pop(t)
                    pending.discard(t)
                else:
                    stale.add(t)
                    events.append((day, t, "locked", values[t]))
        start = cash + sum(values.values()) + conversion * cost
        instr = None
        if setup in ("SPY", "QQQ"):
            if first:
                instr = {setup: 1.0}
            state = "HOLD"
        elif setup == "V4E":
            bull, bond = p.old[decision]
            target = (
                {"SPY": 0.25, "QQQ": 0.75}
                if bull
                else {"SPY": 0.25, **({"IEF": 0.75} if bond else {})}
            )
            if month or target != pw:
                instr = target
            pw = target
            state = "BULL" if bull else "BEAR"
        elif month:
            g, v, n, guard = MODELS[setup]
            st = p.signals[decision]
            ranking = p.rankings[decision, g, v]
            # Before the first trade of the month the shares are those held at the prior close.
            instr = weights(guard, st, ranking, incumbent, n)
            state = "BULL" if st[guard] else "BEAR"
            if not st[guard]:
                assert instr.get("SPY", 0) == 0.25
        if instr is not None:
            # Remove a security into cash, not a newly ranked substitute.
            if fixed is not None:
                instr = fixed[p.dates[decision]]
            if excluded:
                instr = {t: k for t, k in instr.items() if t != excluded}
            queue[i + delay] = (instr, decision)
        if i in queue:
            target, signal = queue.pop(i)
            assert signal < i
            missing = {t for t in target if not np.isfinite(p.o[i, p.index[t]])}
            for t in sorted(missing - set(values)):
                events.append((day, t, "no_open", target[t]))
            previous = values
            values, cash, turn, fee = rebalance(
                values, cash, target, cost, stale | missing
            )
            pending = stale - set(target)
            if debug:
                trades.append(
                    dict(
                        signal=p.dates[signal],
                        open=day,
                        code=setup,
                        state=state,
                        nav=start,
                        fee=fee,
                        turnover=turn,
                        pre=dict(previous),
                        post=dict(values),
                        target=dict(target),
                        cash=cash,
                        missing=sorted(missing),
                    )
                )
        elif pending - stale:
            # An exit blocked on the scheduled rebalance can execute on the next genuine open.
            for t in sorted(pending - stale):
                if t not in values:
                    continue
                sold = values.pop(t)
                turn += sold
                fee += cost * sold
                cash += sold * (1 - cost)
                events.append((day, t, "deferred_exit", sold))
            pending.intersection_update(stale)
        turn += conversion
        fee += cost * conversion
        post = cash + sum(values.values())
        assert start > 0 and abs(post + fee - start) < 1e-9 * start and cash >= 0, (
            day,
            start,
            post,
            fee,
        )
        if values:
            for t in values:
                j = p.index[t]
                if t in stale:
                    continue
                price = p.o[i, j]
                cl = p.c[i, j]
                assert price > 0 and cl > 0, (day, t)
                before = values[t]
                values[t] *= cl / price
                log(t, values[t] - before)
                last[t] = i
        finish = cash + sum(values.values())
        rows.append(
            (
                day,
                setup,
                state,
                start,
                post,
                finish,
                turn / start,
                fee / start,
                cash / finish,
            )
        )
    frame = pd.DataFrame(
        rows, columns="date code state pre post close turnover fees cash".split()
    ).set_index("date")
    frame["ret"] = np.r_[frame.pre.to_numpy()[1:], frame.close.iloc[-1]] / frame.pre - 1
    assert abs(np.prod(1 + frame.ret) - frame.close.iloc[-1]) < 1e-8 * max(
        1, frame.close.iloc[-1]
    )
    return Result(frame, trades, events, contrib)


def stats(frame):
    """The last mark is next open for a linked segment, same-day close at a sealed cutoff."""
    x = frame
    nav = x[["pre", "post", "close"]].to_numpy().ravel() / x.pre.iloc[0]
    end = float(np.prod(1 + x.ret.to_numpy()))
    nav = np.r_[nav, end]
    draw = 1 - nav / np.maximum.accumulate(nav)
    days = (pd.Timestamp(x.index[-1]) - pd.Timestamp(x.index[0])).days + 1
    years = days / 365.2425
    returns = x.ret.to_numpy()
    return dict(
        cagr=end ** (1 / years) - 1,
        drawdown=float(draw.max()),
        total=end - 1,
        volatility=float(np.std(returns, ddof=1) * np.sqrt(252)),
        turnover=float(x.turnover.sum() / years),
        cost_drag=float(x.fees.sum() / years),
        days=len(x),
        avg_cash=float(x.cash.mean()),
        worst_day=float(returns.min()),
    )


def annual(frame):
    return {
        int(y): float(np.prod(1 + g.ret) - 1)
        for y, g in frame.groupby(frame.index.str[:4])
    }
