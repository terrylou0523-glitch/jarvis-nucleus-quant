"""Independent synthetic unit ledger and fee solver on identical ranks and daily changes.
Reconstruct every rebalance directly without the original schedule function or order logs.
"""

import numpy as np
import pandas as pd
from evaluate11 import COSTS, save
from events13 import FIRST, OUT, panel
from scipy.optimize import brentq
from trade13 import SPECS, docs, periods


def reconstruct(p, start, end, cost, m, reg, *, fallback=0.70):
    if not 0 <= fallback <= 1:
        raise ValueError("Invalid unverified recovery assumption")
    lo = int(p.ypos[start][0])
    hi = int(p.ypos[end][-1]) + 1
    rate = cost / 1e4
    fund = 1.0
    hold = {}
    quote = {}
    missing = {}
    queued = set()
    bull = False
    observed = []
    tax = 0.0
    released = 0
    exit_count = 0
    for h in range(lo, hi):
        row = p.signals.get(h)
        reset = False
        if row and (row["monthly"] if m.frequency == "M" else row["weekly"]):
            assert row["signal"] < row["trade"] == p.days[h]
            if row["bull"]:
                names = row[m.method]
                n = m.count
                keep = [
                    j
                    for rank, j in enumerate(names)
                    if bull and j in hold and rank < 2 * n
                ]
                fill = [j for j in names if j not in keep]
                weights = dict.fromkeys((keep + fill)[:n], 1.0 / n)
            else:
                weights = {p.spy: 0.25}
            reset = set(weights) != set(hold) or bool(row["bull"]) != bull
            bull = bool(row["bull"])
        if h > lo:
            fund *= 1.0 + p.bills[h]
            for j in list(hold):
                r = float(p.returns[h, j])
                if np.isfinite(r):
                    quote[j] *= 1.0 + r
                if p.tradeable[h, j]:
                    missing.pop(j, None)
                elif h - missing.setdefault(j, h) == 19 or h == hi - 1:
                    day = p.days[h]
                    filing = reg.get((p.labels[j], p.days[missing[j] - 1]))
                    priced = (
                        filing is not None
                        and filing.evidence == "filings"
                        and filing.evidence_by < day
                        and (filing.ratio == 0 or filing.quote_by < day)
                    )
                    proceeds = (
                        hold.pop(j)
                        * quote.pop(j)
                        * (filing.gross_recovery if priced else fallback)
                    )
                    tax += proceeds * rate
                    fund += proceeds * (1 - rate)
                    del missing[j]
                    queued.discard(j)
                    released += 1
        old = {j: v * quote[j] for j, v in hold.items()}
        if reset:
            w = {j: v for j, v in weights.items() if p.tradeable[h, j]}
            book = {j: v for j, v in old.items() if j not in missing}
            gross = sum(book.values()) + fund
            keys = book.keys() | w.keys()

            def error(value, w=w, book=book, gross=gross, keys=keys):
                return (
                    value
                    + rate
                    * sum(abs(w.get(j, 0.0) * value - book.get(j, 0.0)) for j in keys)
                    - gross
                )

            net = (
                brentq(error, 0.0, gross, xtol=1e-15, rtol=1e-14) if gross > 0 else 0.0
            )
            tax += gross - net
            fund = max(0.0, net * (1.0 - sum(w.values())))
            for j in book.keys() - w.keys():
                del hold[j], quote[j]
            for j, v in w.items():
                hold[j] = net * v / quote.setdefault(j, 1.0)
            queued = missing.keys() - weights.keys()
        else:
            for j in queued - missing.keys():
                fund += old[j] * (1.0 - rate)
                tax += old[j] * rate
                del hold[j], quote[j]
                exit_count += 1
            queued.intersection_update(missing)
        observed.append(fund + sum(v * quote[j] for j, v in hold.items()))
    return np.array(observed), exit_count, released, tax


def verify():
    rows = []
    for u in FIRST:
        p = panel(u)
        reg = docs(u)
        for key, (start, end) in periods(u).items():
            g = pd.read_csv(OUT / u / (key + "_grid.csv"))
            actual = pd.read_csv(OUT / u / (key + "_equity.csv.gz"))
            for m in SPECS:
                for b in COSTS:
                    r = g[(g.code == m.code) & (g.bps == b)].iloc[0]
                    nav, sold, pay, fee = reconstruct(p, start, end, b, m, reg)
                    expected = actual[m.code + "_" + str(b)].to_numpy()
                    err = np.max(np.abs(nav / expected - 1.0))
                    assert err < 1.0e-8 and sold == r.exits and pay == r.payments, (
                        u,
                        key,
                        m.code,
                        b,
                        err,
                        sold,
                        r.exits,
                        pay,
                        r.payments,
                    )
                    rows.append(
                        dict(
                            universe=u,
                            period=key,
                            code=m.code,
                            bps=b,
                            days=len(nav),
                            exits=sold,
                            payments=pay,
                            total_fees=fee,
                            max_relative_error=err,
                        )
                    )
            print(
                u,
                key,
                len(rows),
                "relative error through all checks",
                max(r["max_relative_error"] for r in rows),
                flush=True,
            )
            save(pd.DataFrame(rows), OUT / "rebuild.csv")


if __name__ == "__main__":
    verify()
