"""Apply the predeclared monthly R10 rule and controls. No returns printed until settlement audit."""

from dataclasses import dataclass

import pandas as pd
from size14 import BASE, OUT, RANGES, D, panel
from trade13 import PAST, docs, trade


@dataclass(frozen=True)
class Model:
    method: str
    count: int
    frequency: str = "M"

    @property
    def code(self):
        return f"{self.method}{self.count}"


TRIALS = [Model(n, q) for n in ["R", "P"] for q in [10, 20]]
PRIMARY = "R10"
PERIODS = {"linked": (1995, 2024), "first": (1995, 2009), "later": (2010, 2024)}


def register():
    reg = docs(PAST)
    path = BASE / "additional.csv"
    if path.exists():
        for a in pd.read_csv(path).itertuples():
            reg[a.asset, a.last_session] = a
    return reg


def claims():
    receipts = []
    reg = register()
    for k in RANGES:
        p = panel(k)
        for s in TRIALS:
            for period, (a, b) in PERIODS.items():
                f, t = trade(p, s, a, b, 25, reg)
                cases = [t]
                if s.code == PRIMARY:
                    cases.append(trade(p, s, a, b, 25, reg, fixed=t.orders, delay=1)[1])
                for lag, case in enumerate(cases):
                    for row in case.receipts:
                        receipts.append(
                            dict(universe=k, period=period, code=s.code, lag=lag, **row)
                        )
        print(k, "securities ever ranked", p.spy, flush=True)
    z = pd.DataFrame(receipts)
    q = z[~z.verified].sort_values("day").drop_duplicates(["asset", "last_session"])
    z.to_csv(OUT / "claims.csv", index=False)
    q.to_csv(D / "need.csv", index=False)
    print(
        "postings",
        len(z),
        "events",
        z.asset.nunique(),
        "missing",
        len(q),
        "missing for named strategy",
        len(
            z[(z.code == PRIMARY) & ~z.verified & z.universe.eq("broad")].asset.unique()
        ),
        flush=True,
    )


if __name__ == "__main__":
    claims()
