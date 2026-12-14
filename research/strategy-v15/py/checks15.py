"""Fixed P10 only. Independent start points, costs, block bootstrap and recovery bounds."""

import sys

import numpy as np
import pandas as pd
from evaluate11 import reference, save
from inference import bootstrap, consistent
from orders14 import PERIODS, Model
from rebuild13 import reconstruct
from replica15 import OUT, SIZES, V14
from size15 import panel as size_panel
from sleeves import by_year, performance
from transfer15 import RANGES, REF, claims, evidence, panel, trade

CODE = "P10"


def run(key, p, period, a, b):
    reg = evidence(key)
    folder = OUT / key
    folder.mkdir(exist_ok=True)
    ref = REF.get(key, "US")
    bench = reference(p, ref, a, b)
    labels = {ref: bench.nav}
    record = []
    checks = []
    annual = []
    resample = []
    log = []
    claims_all = []
    blocked = []
    verify = []

    def keep(label, cost, nav, stats=None):
        years = by_year(p, nav)
        unknown = 0 if stats is None else sum(not a["verified"] for a in stats.receipts)
        record.append(
            dict(
                code=label,
                bps=cost,
                **performance(p, nav),
                **consistent(years, by_year(p, bench)),
                unknown=unknown,
                claims=0 if stats is None else len(stats.receipts),
            )
        )
        for yr, growth in years.items():
            annual.append(
                dict(code=label, bps=cost, year=yr, partial=yr == 2026, ret=growth)
            )

    keep(ref, 0, bench)
    if ref != "SPY":
        spy = reference(p, "SPY", a, b)
        labels["SPY"] = spy.nav
        keep("SPY", 0, spy)
    for bps in [10, 25, 50]:
        x, s = trade(p, a, b, bps, reg, detail=True)
        keep(CODE, bps, x, s)
        column = CODE + "_" + str(bps)
        labels[column] = x.nav
        nav, sold, paid, fee = reconstruct(p, a, b, bps, Model("P", 10), reg)
        err = np.max(np.abs(nav / x.nav - 1))
        assert err < 1.0e-8 and paid == len(s.receipts)
        if key == "large":
            base = pd.read_csv(V14 / "out/large" / (period + "_equity.csv.gz"))[
                column
            ].to_numpy()
            assert np.max(np.abs(nav / base - 1)) < 1.0e-8
        verify.append(
            dict(
                scope=key,
                period=period,
                code=CODE,
                bps=bps,
                days=len(nav),
                max_relative_error=err,
                receipts=paid,
            )
        )
        if bps == 25:
            for r in s.monthly:
                log.append(dict(code=CODE, bps=bps, **r))
            for r in s.receipts:
                claims_all.append(dict(code=CODE, bps=bps, **r))
            for day, t in s.blocked:
                blocked.append(dict(day=day, asset=t))
        top = max((j for j in x.pnl if j != p.spy), key=x.pnl.get, default=None)
        info = dict(
            code=CODE, bps=bps, best_asset=p.labels[top] if top is not None else None
        )
        for name, kw in [
            ("one_day_later", dict(delay=1)),
            ("no_interest", dict(no_cash=True)),
            ("omit_top", dict(exclude=top)),
            ("written_off", dict(fallback=0.0)),
            ("flat", dict(fallback=1.0)),
        ]:
            y, book = trade(p, a, b, bps, reg, fixed=s.orders, **kw)
            stats = performance(p, y)
            info[name] = stats["cagr"]
            info[name + "_dd"] = stats["drawdown"]
            info[name + "_unknown"] = sum(not r["verified"] for r in book.receipts)
        checks.append(info)
        roll = bootstrap(
            pd.DataFrame(dict(US=bench.ret, P10=x.ret)), record[0]["years"]
        )
        for tag in ("excess", "target"):
            roll[tag + "_p202"] = np.minimum(1.0, 202 * roll[tag + "_p"])
        roll["bps"] = bps
        resample.append(roll)
    for k, v in [
        ("annual", annual),
        ("grid", record),
        ("checks", checks),
        ("orders", log),
        ("payments", claims_all),
        ("blocked", blocked),
        ("rebuild", verify),
    ]:
        target = folder / (period + "_" + k + ".csv")
        if v:
            save(pd.DataFrame(v), target)
        else:
            target.unlink(missing_ok=True)
    save(pd.concat(resample), folder / (period + "_resampling.csv"))
    save(
        pd.DataFrame(dict(date=p.days[bench.lo : bench.hi], **labels)),
        folder / (period + "_equity.csv.gz"),
    )
    c = record[-2]
    print(
        key,
        period,
        "P10",
        round(c["cagr"] * 100, 2),
        "drawdown",
        round(c["drawdown"] * 100, 2),
        "compare",
        ref,
        round(record[0]["cagr"] * 100, 2),
        "unverified",
        c["unknown"],
        flush=True,
    )


def evaluate(k):
    p = panel(k) if k in RANGES else size_panel(k)
    periods = RANGES.get(k, PERIODS)
    claims(p, k, periods)
    for w, (a, b) in periods.items():
        run(k, p, w, a, b)


if __name__ == "__main__":
    for k in sys.argv[1:] or list(SIZES) + list(RANGES):
        evaluate(k)
