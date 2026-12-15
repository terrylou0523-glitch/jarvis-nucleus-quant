"""Build local, untracked inputs from the dated version-15 panels.

Only the frozen P10 strategy may select stocks. The risk overlays see its
current holdings, not the union of securities it might trade in future.
"""

import json
import os
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
DATA = Path(os.environ.get("JDATA", ROOT / "in"))
OUT = Path(os.environ.get("JOUT", ROOT / "out"))
V15 = ROOT.parent / "strategy-v15" / "out"
PERIODS = {
    "large": {"linked": (1995, 2024), "first": (1995, 2009), "later": (2010, 2024)},
    "filings": {
        "linked": (2022, 2026),
        "recent": (2025, 2026),
        "overlap": (2022, 2024),
    },
    "sp500": {"linked": (2012, 2026)},
    "nasdaq": {"linked": (2020, 2026)},
    "vintage": {"linked": (2005, 2019)},
    "vanguard": {"linked": (2020, 2026)},
    "early": {"linked": (1970, 1994)},
}


def source(key):
    from size15 import panel as us_panel
    from transfer15 import panel

    if key == "large":
        return us_panel(key)
    if key == "early":
        import early15 as early

        cache = DATA / "earlyrows.json"
        if not cache.exists():
            early.OUT.mkdir(parents=True, exist_ok=True)
            cache.write_text(json.dumps(early.prepare()))
        return early.panel(json.loads(cache.read_text()))
    return panel(key)


def collect(key):
    from early15 import trade as early_trade
    from orders14 import Model
    from sleeves import performance
    from transfer15 import evidence, trade

    p = source(key)
    proof = {} if key == "early" else evidence(key)
    # Keep only documented terms. Verification dates are checked at settlement.
    ev = [
        (
            k[0],
            k[1],
            v.evidence,
            str(v.evidence_by),
            float(v.ratio or 0),
            str(v.quote_by),
            float(v.gross_recovery),
        )
        for k, v in proof.items()
        if v.evidence == "filings"
    ]
    records = {}
    for period, (a, b) in PERIODS[key].items():
        e0 = pd.read_csv(V15 / key / (period + "_equity.csv.gz"))
        for bps in [10, 25, 50]:
            if key == "early":
                f, x = early_trade(p, Model("P", 10), a, b, bps, {}, fallback=0.70)
            else:
                f, x = trade(p, a, b, bps, proof)
            vals = e0["P10_" + str(bps) + ("_70" if key == "early" else "")].to_numpy()
            assert np.allclose(f.nav, vals, rtol=1e-8, atol=1e-12)
            if bps == 25:
                print(
                    key,
                    period,
                    round(performance(p, f)["cagr"], 5),
                    "unconfirmed",
                    sum(not t["verified"] for t in x.receipts),
                    flush=True,
                )
                records[period] = [
                    dict(h=int(h), bull=bool(row[1]), names=list(map(int, row[2])))
                    for h, row in x.orders.items()
                ]
    groups = [
        dict(
            h=int(h),
            bull=bool(s["bull"]),
            day=s["signal"],
            ranks=list(map(int, s["P"])),
        )
        for h, s in p.signals.items()
    ]
    (DATA / (key + ".json")).write_text(
        json.dumps(dict(groups=groups, orders=records, evidence=ev))
    )
    np.savez_compressed(
        DATA / (key + ".npz"),
        dates=p.dates,
        labels=np.array(p.labels),
        bills=p.bills,
        returns=p.returns,
        tradeable=p.tradeable,
    )
    if key == "sp500":
        p.sp.to_csv(DATA / "members.csv", index=False)


def panel(key):
    q = np.load(DATA / (key + ".npz"), allow_pickle=False)
    p = SimpleNamespace(**dict(q))
    d = json.loads((DATA / (key + ".json")).read_text())
    p.proof = {
        (name, day): (evidence, ratio, price_day, gross)
        for name, day, _, evidence, ratio, price_day, gross in d["evidence"]
    }
    p.groups = {int(g["h"]): g for g in d["groups"]}
    p.orders = {
        period: {z["h"]: z for z in events} for period, events in d["orders"].items()
    }
    p.days = p.dates.astype(str).tolist()
    p.spy = len(p.labels) - 1
    p.years = p.dates.astype("datetime64[Y]").astype(int) + 1970
    p.months = p.dates.astype("datetime64[M]").astype(int)
    p.ends = np.flatnonzero(np.r_[np.diff(p.months) > 0, True])
    p.weeks = pd.DatetimeIndex(p.dates).to_period("W-FRI").asi8
    p.incomplete = key not in ("early", "vintage", "large")
    p.ypos = {int(y): np.flatnonzero(p.years == y) for y in np.unique(p.years)}
    return p


if __name__ == "__main__":
    import sys

    DATA.mkdir(exist_ok=True, parents=True)
    for key in sys.argv[1:] or PERIODS:
        collect(key)
