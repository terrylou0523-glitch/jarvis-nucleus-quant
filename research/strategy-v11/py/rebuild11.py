"""Reconstruct wealth using synthetic units, Brent fee roots, and local mean windows.

Shared inputs: constituent ranks, price changes, observability, settlement table and calendar.
Neither the simulation portfolio nor the exported signals are used as inputs.
"""

import numpy as np
import pandas as pd
from evaluate11 import COSTS, periods, save
from exits import MODELS, evidence
from quotes11 import OUT, START, panel
from scipy.optimize import brentq


def moving(p, h, j, window):
    if not window:
        return True
    if not p.tradeable[h - window : h, j].all():
        return None
    a = p.returns[h - window + 1 : h, j]
    # Historical levels carried on a price day that lacks a total-return record.
    z = np.r_[1.0, np.cumprod(1 + np.nan_to_num(a.astype(float), nan=0.0))]
    return bool(z[-1] > z.mean())


def reconstruct(p, start, end, cost, m, reg):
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
        if row:
            assert row["signal"] < row["trade"] == p.days[h]
            if row["bull"]:
                names = row[m.method]
                n = m.count
                held = [j for j in names[: 2 * n] if j in hold] if bull else []
                order = dict.fromkeys(held + names)
                weights = {
                    j: 1.0 / n for j in list(order)[:n] if moving(p, h, j, m.gate)
                }
            else:
                weights = {p.spy: 0.25}
            bull = bool(row["bull"])
        elif bull and m.gate:
            queued.update(t for t in hold if moving(p, h, t, m.gate) is False)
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
                        * (filing.gross_recovery if priced else 0.70)
                    )
                    tax += proceeds * rate
                    fund += proceeds * (1 - rate)
                    del missing[j]
                    queued.discard(j)
                    released += 1
        old = {j: v * quote[j] for j, v in hold.items()}
        if row:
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
    for u in START:
        p = panel(u)
        reg = evidence(p)
        for key, (start, end) in periods(u).items():
            g = pd.read_csv(OUT / u / (key + "_grid.csv"))
            actual = pd.read_csv(OUT / u / (key + "_equity.csv.gz"))
            for m in MODELS:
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
