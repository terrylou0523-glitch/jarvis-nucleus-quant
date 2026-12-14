"""Daily single-name trend exits after the signal. Always book old positions first."""

from dataclasses import dataclass
from itertools import product
from math import isfinite
from types import SimpleNamespace

import numpy as np
import pandas as pd
from ledger import rebalance
from payout import register
from quotes11 import BASE, US, V10
from sleeves import Fund


@dataclass(frozen=True)
class Trial:
    method: str
    count: int
    gate: int

    @property
    def code(self):
        return f"{self.method}{self.count:02d}-{self.gate:02d}"


MODELS = [Trial(*p) for p in product(("M", "C"), (6, 12), (0, 50, 100))]
NOMINEES = ("M06-50", "C06-50")
SPECS = {s.code: s for s in MODELS}


def evidence(p):
    if p.universe == US:
        a = {(k, r.last_session): r for k, r in register().items()}
    else:
        a = {
            (r.asset, r.last_session): r
            for r in pd.read_csv(V10 / "terms.csv").itertuples()
        }
    path = BASE / "additional.csv"
    if path.is_file():
        for r in pd.read_csv(path).itertuples():
            if (r.universe == US) == (p.universe == US):
                a[r.asset, r.last_session] = r
    return a


def admissible(p, h, j, k):
    return not k or (p.sufficient[k][h, j] and p.above[k][h, j])


def next_order(p, t, setup, book, was_bull):
    # t is the earliest execution day. No observations on t are read here.
    row = p.signals.get(t)
    if row is not None:
        if not row["bull"]:
            return ("month", False, {p.spy: 0.25}, ())
        n = setup.count
        queue = row[setup.method]
        keep = [v for v in queue[: 2 * n] if v in book and was_bull]
        slate = (keep + [v for v in queue if v not in keep])[:n]
        targets = {v: 1.0 / n for v in slate if admissible(p, t - 1, v, setup.gate)}
        return ("month", True, targets, tuple(slate))
    if setup.gate and was_bull:
        w = setup.gate
        stops = tuple(
            sorted(
                v
                for v in book
                if v != p.spy and p.sufficient[w][t - 1, v] and not p.above[w][t - 1, v]
            )
        )
        if stops:
            return ("exit", True, {}, stops)
    return None


def price_out(note, day, fallback):
    if (
        note
        and note.evidence == "filings"
        and note.evidence_by < day
        and (not note.ratio or note.quote_by < day)
    ):
        assert isfinite(note.gross_recovery) and 0 <= note.gross_recovery < 5
        return note.gross_recovery, True
    return fallback, False


def simulate(
    p,
    settings,
    first,
    last,
    bps,
    proof,
    *,
    fallback=0.70,
    delay=0,
    fixed=None,
    exclude=None,
    no_cash=False,
    detail=False,
    decide_order=next_order,
):
    assert 0.0 <= fallback <= 1 and bps >= 0 and delay in (0, 1)
    assert not delay or fixed is not None
    lo = int(p.ypos[first][0])
    hi = int(p.ypos[last][-1]) + 1
    n = hi - lo
    pre, nav, traded, cash_left, fees = np.zeros((5, n))
    plan = {}
    book = {}
    stale = {}
    pending = set()
    pnl = {}
    interest = 0.0
    cash = 1.0
    bull = False
    payments = []
    orders = []
    sales = []
    blocked = []
    rate = bps / 1e4
    for h in range(lo, hi):
        i = h - lo
        if fixed is not None:
            order = fixed.get(h - delay)
        else:
            order = decide_order(p, h, settings, book, bull)
            if order is not None:
                plan[h] = order
        locked = set()
        fee = 0.0
        turn = 0.0
        spent = 0.0
        if i:
            add = 0.0 if no_cash else cash * p.bills[h]
            cash += add
            interest += add
            for j, v in list(book.items()):
                r = float(p.returns[h, j])
                if isfinite(r):
                    delta = r * v
                    book[j] += delta
                    pnl[j] = pnl.get(j, 0.0) + delta
                if p.tradeable[h, j]:
                    stale.pop(j, None)
                else:
                    first_miss = stale.setdefault(j, h)
                    if h - first_miss >= 19 or h == hi - 1:
                        name = p.labels[j]
                        when = p.days[first_miss - 1]
                        note = proof.get((name, when))
                        mult, ok = price_out(note, p.days[h], fallback)
                        mark = book.pop(j)
                        gross = mark * mult
                        cash += gross
                        spent += gross * rate
                        pnl[j] = pnl.get(j, 0.0) + gross - mark
                        pending.discard(j)
                        del stale[j]
                        payments.append(
                            dict(
                                day=p.days[h],
                                asset=name,
                                last_session=when,
                                days=h - first_miss + 1,
                                verified=ok,
                                gross=mult,
                            )
                        )
                    else:
                        locked.add(j)
        cash -= spent
        pre[i] = cash + sum(book.values())
        sales_due = set()
        if order is not None and order[0] == "month":
            _, bull, goal, slate = order
            desired = {j: w for j, w in goal.items() if j != exclude}
            unavailable = {j for j in desired if not p.tradeable[h, j]}
            if detail and unavailable:
                blocked.extend((p.days[h], p.labels[j]) for j in unavailable)
            book, cash, fee, turn = rebalance(
                book, cash, desired, locked | unavailable, bps
            )
            pending = locked - desired.keys()
            if detail:
                orders.append(
                    dict(
                        signal=p.days[h - delay - 1],
                        trade=p.days[h],
                        bull=bull,
                        ranked=" ".join(p.labels[j] for j in slate),
                        target=" ".join(p.labels[j] for j in desired),
                        names=len(desired),
                        exposure=sum(desired.values()),
                        held=" ".join(p.labels[j] for j in book),
                        locked=len(locked),
                        missing=len(unavailable),
                    )
                )
        else:
            if order:
                assert order[0] == "exit"
                sales_due = set(order[3]) & book.keys()
                pending.update(sales_due)
            for j in sorted(pending - locked):
                mark = book.pop(j)
                turn += mark
                if detail:
                    sales.append((h, j, mark / pre[i]))
            pending.intersection_update(locked)
            fee = turn * rate
            cash += turn - fee
        nav[i] = sum(book.values()) + cash
        assert (
            cash >= -1e-10
            and nav[i] > 0
            and abs(pre[i] - nav[i] - fee) < 1e-9 * max(1.0, nav[i])
        )
        traded[i] = turn + (spent / rate if rate else 0.0)
        fees[i] = fee + spent
        cash_left[i] = cash
    assert abs(1.0 + sum(pnl.values()) + interest - fees.sum() - nav[-1]) < 1e-8 * max(
        1.0, nav[-1]
    )
    fund = Fund(lo, hi, pre, nav, traded, cash_left, fees, pnl)
    stats = SimpleNamespace(
        orders=plan if fixed is None else fixed,
        receipts=payments,
        monthly=orders,
        sales=sales,
        blocked=blocked,
    )
    return fund, stats


def discover(key):
    from quotes11 import OUT, START, panel

    p = panel(key)
    regs = evidence(p)
    trials = []
    horizon = int(p.years[-1])
    for m in MODELS:
        _, s = simulate(p, m, START[key], horizon, 25, regs)
        trials.extend(dict(code=m.code, **r) for r in s.receipts)
        if m.code in NOMINEES:
            _, delayed = simulate(
                p, m, START[key], horizon, 25, regs, fixed=s.orders, delay=1
            )
            trials.extend(dict(code=m.code + "+1", **r) for r in delayed.receipts)
    records = pd.DataFrame(
        trials,
        columns=["code", "day", "asset", "last_session", "days", "verified", "gross"],
    )
    records.to_csv(OUT / key / "ledger_events.csv", index=False, float_format="%.11g")
    print(
        "receipts",
        key,
        len(records),
        records.asset.nunique(),
        "unknown",
        records[~records.verified.astype(bool)].asset.nunique(),
        flush=True,
    )


if __name__ == "__main__":
    from quotes11 import START

    for u in START:
        discover(u)
