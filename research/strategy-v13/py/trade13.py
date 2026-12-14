"""Trade only on membership changes, with no partial backfill or earnings-day trading."""

from dataclasses import dataclass
from itertools import product
from types import SimpleNamespace

import pandas as pd
from events13 import FIRST, OUT, PAST, SP, D, panel
from exits import evidence, simulate
from vintage import register12


@dataclass(frozen=True)
class Spec:
    method: str
    count: int
    frequency: str

    @property
    def code(self):
        return f"{self.method}{self.count:02d}{self.frequency}"


SPECS = [Spec(*s) for s in product(["D", "E", "M"], [8, 16], ["W", "M"])]
PRIMARY = "D08W"
RULES = {s.code: s for s in SPECS}


def schedule(p, t, m, book, bull):
    row = p.signals.get(t)
    if row is None or not row[{"W": "weekly", "M": "monthly"}[m.frequency]]:
        return None
    if not row["bull"]:
        if not bull and set(book) == {p.spy}:
            return None
        return ("month", False, {p.spy: 0.25}, ())
    n = m.count
    ranks = row[m.method]
    carry = [j for j in ranks[: 2 * n] if j in book and bull]
    order = (carry + [j for j in ranks if j not in carry])[:n]
    if bull and set(order) == set(book):
        return None
    return ("month", True, {j: 1.0 / n for j in order}, tuple(order))


def docs(key):
    book = register12() if key == PAST else evidence(SimpleNamespace(universe=key))
    extra = D.parent / "additional.csv"
    if extra.is_file():
        for row in pd.read_csv(extra).itertuples():
            if (row.kind == PAST) == (key == PAST):
                book[row.asset, row.last_session] = row
    return book


def trade(p, m, first, last, cost, reg, **kw):
    return simulate(p, m, first, last, cost, reg, decide_order=schedule, **kw)


def periods(k):
    if k == PAST:
        return {"linked": (2005, 2019), "early": (2005, 2011), "late": (2012, 2019)}
    if k == SP:
        return {"linked": (2012, 2026), "late": (2020, 2026), "recent": (2025, 2026)}
    return {"linked": (2020, 2026), "recent": (2025, 2026)}


def discover(u):
    p = panel(u)
    reg = docs(u)
    events = []
    for k, (start, end) in periods(u).items():
        for s in SPECS:
            x, t = trade(p, s, start, end, 25, reg)
            runs = [t]
            if s.code == PRIMARY:
                runs.append(
                    trade(p, s, start, end, 25, reg, delay=1, fixed=t.orders)[1]
                )
            for lag, b in enumerate(runs):
                for r in b.receipts:
                    events.append(dict(period=k, code=s.code, lag=lag, **r))
    data = pd.DataFrame(
        events,
        columns=[
            "period",
            "code",
            "lag",
            "day",
            "asset",
            "last_session",
            "days",
            "verified",
            "gross",
        ],
    )
    data.to_csv(OUT / u / "claims.csv", index=False)
    missing = data[~data.verified.astype(bool)].drop_duplicates(
        ["asset", "last_session"]
    )
    print(
        "claims",
        u,
        len(data),
        data.asset.nunique(),
        "unverified",
        len(missing),
        "primary unknown",
        data[(data.code == PRIMARY) & ~data.verified.astype(bool)].asset.nunique(),
        flush=True,
    )


if __name__ == "__main__":
    for key in FIRST:
        discover(key)
