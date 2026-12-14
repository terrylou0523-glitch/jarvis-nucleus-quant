"""Carry actual capital and holding state into the later filing and price source."""

from types import SimpleNamespace
from unittest.mock import patch

import evaluate11
import numpy as np
import pandas as pd
import quotes11
import rebuild11
from exits import MODELS, evidence
from quotes11 import NPORT, US
from rebuild11 import moving as plain_moving
from rebuild11 import reconstruct
from vintage import OUT, V10, make, register12


def join():
    a = make()
    with patch.object(quotes11, "OUT", OUT / "chain"):
        b = quotes11.transfer_panel(NPORT)
    start = int(b.ypos[2020][0])
    assert a.days[-1] == b.days[start - 1] == "2019-12-31"
    assert b.signals[start]["signal"] == a.days[-1]
    c = SimpleNamespace(universe=US, incomplete=True)
    n = len(a.days)
    c.days = a.days + b.days[start:]
    c.dates = np.array(c.days, dtype="datetime64[D]")
    assert np.all(c.dates[1:] > c.dates[:-1])
    c.years = c.dates.astype("datetime64[Y]").astype(int) + 1970
    c.ypos = {int(v): np.flatnonzero(c.years == v) for v in np.unique(c.years)}
    c.months = c.dates.astype("datetime64[M]").astype(int)
    c.begins = np.flatnonzero(np.r_[True, np.diff(c.months) > 0])
    c.ends = np.flatnonzero(np.r_[np.diff(c.months) > 0, True])
    c.bills = np.r_[a.bills, b.bills[start:]]
    c.bench = {
        k: np.r_[v, b.bench[k][start:] * (v[-1] / b.bench[k][start - 1])]
        for k, v in a.bench.items()
    }
    m = pd.read_csv(V10 / "out/repair.csv")
    bridge = m[
        m.security.notna()
        & m.asset.isin(b.labels)
        & (m.start <= "2019-12-31")
        & (m.end >= "2019-12-31")
    ]
    bridge = bridge[bridge.security.isin(a.labels)]
    assert bridge.security.is_unique and bridge.asset.is_unique
    lookup = bridge.set_index("security").asset.to_dict()
    lookup["SPY"] = "SPY"
    orders = pd.read_csv(OUT / "vintage/history/linked_orders.csv")
    final = orders[orders.trade == a.days[max(a.signals)]]
    candidates = set(" ".join(final.held.fillna("")).split()) | set(
        " ".join(final.ranked.fillna("")).split()
    )
    assert candidates.issubset(lookup.keys())
    carry = []
    for label in sorted(candidates):
        i = a.labels.index(label)
        j = b.labels.index(lookup[label])
        assert a.tradeable[-1, i] and b.tradeable[start - 1, j]
        z = a.returns[-20:, i]
        w = b.returns[start - 20 : start, j]
        largest = np.max(np.abs(z - w))
        assert largest < 0.003 and np.isfinite(b.returns[start, j]), (label, largest)
        carry.append(
            dict(
                security=label,
                asset=lookup[label],
                available=True,
                greatest_return_difference=largest,
            )
        )
    pd.DataFrame(carry).to_csv(OUT / "chain/bridge.csv", index=False)

    # Only assets present in a candidate queue ever need to be held.
    def active(p):
        return sorted({j for x in p.signals.values() for k in ["M", "C"] for j in x[k]})

    left = active(a)
    right = active(b)
    right = sorted(set(right) | {b.labels.index(lookup[x]) for x in candidates})

    def symbol(x):
        return lookup.get(x, x)

    labels = sorted({symbol(a.labels[j]) for j in left} | {b.labels[j] for j in right})
    c.labels = labels + ["SPY"]
    c.spy = len(labels)
    positions = {k: i for i, k in enumerate(c.labels)}
    li = [positions[symbol(a.labels[j])] for j in left]
    ri = [positions[b.labels[j]] for j in right]
    assert len(set(li)) == len(left) and len(set(ri)) == len(right)

    def stitch(x, y, spy=False, values=False):
        out = np.full(
            (len(c.days), len(labels) + int(spy)),
            np.nan if values else False,
            dtype=float if values else bool,
        )
        out[:n, li] = x[:, left]
        out[n:, ri] = y[start:, right]
        if spy:
            out[:n, c.spy] = x[:, a.spy]
            out[n:, c.spy] = y[start:, b.spy]
        return out

    c.tradeable = stitch(a.tradeable, b.tradeable, True)
    c.returns = stitch(a.returns, b.returns, True, True)
    for k in ["above", "sufficient"]:
        x, y = getattr(a, k), getattr(b, k)
        setattr(c, k, {w: stitch(x[w], y[w]) for w in x})
        # The December 31 signal drives the January 2 rebalance. It must use the
        # same 90/50/100-day price history as the January slate, including new names.
        for w in x:
            getattr(c, k)[w][n - 1, ri] = y[w][start - 1, right]
    c.signals = {}
    for p, offset, values, new in [(a, 0, left, li), (b, n - start, right, ri)]:
        table = dict(zip(values, new, strict=True))
        for h, r in p.signals.items():
            ptr = h + offset
            assert ptr not in c.signals and c.days[ptr] == r["trade"]
            c.signals[ptr] = {**r, **{k: [table[t] for t in r[k]] for k in ("M", "C")}}
    register = {
        (symbol(s), d): v for (s, d), v in register12().items() if d <= "2019-12-31"
    }
    register.update({k: r for k, r in evidence(b).items() if k[1] > "2019-12-31"})
    # The later source uses its own warm-up quotes even for names never held previously.
    # Keep it separate from the main ledger's past returns when re-solving the MA conditions.
    inverse = dict(zip(ri, right, strict=True))

    def cross_ma(panel, h, j, days):
        if h < n:
            return plain_moving(panel, h, j, days)
        return plain_moving(b, h - n + start, inverse[j], days)

    c.check_mean = cross_ma
    return c, register


def run():
    p, reg = join()
    with (
        patch.object(evaluate11, "OUT", OUT / "chain"),
        patch.dict(evaluate11.INDEX, {US: "VTI"}),
    ):
        (OUT / "chain" / US).mkdir(exist_ok=True)
        evaluate11.write_period(p, "linked", 2005, 2026, reg)
    folder = OUT / "chain" / US
    eq = pd.read_csv(folder / "linked_equity.csv.gz")
    past = pd.read_csv(OUT / "vintage" / US / "linked_equity.csv.gz")
    grid = pd.read_csv(folder / "linked_grid.csv")
    assert grid.unknown.fillna(0).eq(0).all()
    table = []
    for m in MODELS:
        for bp in (10, 25):
            name = m.code + "_" + str(bp)
            assert np.allclose(
                past[name], eq[name].iloc[: len(past)], rtol=1.0e-8, atol=1.0e-11
            )
            with patch.object(rebuild11, "moving", p.check_mean):
                nav, sold, redeemed, fees = reconstruct(p, 2005, 2026, bp, m, reg)
            rel = np.max(np.abs(nav / eq[name] - 1))
            assert rel < 1.0e-8, (
                m,
                bp,
                rel,
                eq.date.iloc[np.flatnonzero(np.abs(nav / eq[name] - 1) > 1.0e-8)[0]],
            )
            table.append(
                dict(
                    code=m.code,
                    bps=bp,
                    relative_error=rel,
                    fees=fees,
                    exits=sold,
                    redemptions=redeemed,
                )
            )
    pd.DataFrame(table).to_csv(OUT / "chain/rebuild.csv", index=False)
    print("Chained old and new ledgers with 24 verified paths", flush=True)


if __name__ == "__main__":
    run()
