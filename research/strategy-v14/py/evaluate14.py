"""Return, cost and recovery comparisons including all variants, without substituting controls."""

import sys

import numpy as np
import pandas as pd
from evaluate11 import reference, save
from inference import bootstrap, consistent
from orders14 import PERIODS, PRIMARY, TRIALS, register, trade
from size14 import OUT, RANGES, panel
from sleeves import by_year, performance

COSTS = (10, 25, 50)


def write_period(p, when, start, end, reg):
    base = OUT / p.universe

    def put(df, f):
        save(df, base / (when + "_" + f))

    refname = "US"
    funds = {}
    rows = []
    annual = []
    checks = []
    monthly = []
    recoveries = []

    blocks = []
    settle = []
    missing = []

    def append(code, cost, f, s=None):
        name = code if not cost else code + "_" + str(cost)
        funds[name] = f
        yr = by_year(p, f)
        for y, r in yr.items():
            annual.append(dict(code=code, bps=cost, year=y, partial=y == 2026, ret=r))
        row = dict(code=code, bps=cost, **performance(p, f))
        if s is not None:
            row.update(
                exits=len(s.sales),
                blocked=len(s.blocked),
                payments=len(s.receipts),
                unknown=sum(not r["verified"] for r in s.receipts),
                **consistent(yr, by_year(p, funds[refname])),
            )
            for r in s.receipts:
                settle.append(dict(code=code, bps=cost, **r))
            for d, t in s.blocked:
                missing.append(dict(code=code, bps=cost, day=d, asset=t))
        rows.append(row)

    for k in p.bench:
        f = reference(p, k, start, end)
        if f is not None:
            append(k, 0, f)
    for bp in COSTS:
        sample = {"US": funds[refname].ret}
        for spec in TRIALS:
            code = spec.code
            x, s = trade(p, spec, start, end, bp, reg, detail=True)
            append(code, bp, x, s)
            meta = dict(code=code, bps=bp)
            for fallback in (0.0, 1.0):
                v, w = trade(
                    p, spec, start, end, bp, reg, fixed=s.orders, fallback=fallback
                )
                recoveries.append(dict(**meta, recovery=fallback, **performance(p, v)))
                assert [a["asset"] for a in w.receipts] == [
                    a["asset"] for a in s.receipts
                ]
            assert (
                recoveries[-2]["cagr"]
                <= rows[-1]["cagr"] + 1e-10
                <= recoveries[-1]["cagr"] + 2e-10
            )
            if bp == 25:
                for r in s.monthly:
                    monthly.append(dict(**meta, **r))
            if code != PRIMARY:
                continue
            sample[code] = x.ret
            ig = max((j for j in x.pnl if j != p.spy), key=x.pnl.get, default=None)
            rr = dict(
                **meta,
                **consistent(by_year(p, x), by_year(p, funds[refname])),
                best_asset=p.labels[ig] if ig is not None else None,
            )
            for k, kw in [
                ("one_day_later", dict(delay=1)),
                ("no_interest", dict(no_cash=True)),
                ("omit_top", dict(exclude=ig)),
            ]:
                f, w = trade(p, spec, start, end, bp, reg, fixed=s.orders, **kw)
                m = performance(p, f)
                rr[k] = m["cagr"]
                rr[k + "_dd"] = m["drawdown"]
                rr[k + "_unknown"] = sum(not a["verified"] for a in w.receipts)

            checks.append(rr)
        z = bootstrap(pd.DataFrame(sample), rows[0]["years"])
        z["bps"] = bp
        for k in ["excess", "target"]:
            z[k + "_p202"] = np.minimum(1.0, 202 * z[k + "_p"])
        blocks.append(z)
    days = p.days[funds[refname].lo : funds[refname].hi]
    put(
        pd.DataFrame({"date": days, **{k: v.nav for k, v in funds.items()}}),
        "equity.csv.gz",
    )
    grid = pd.DataFrame(rows)
    for v, k in (
        (grid, "grid"),
        (pd.DataFrame(recoveries), "recovery"),
        (pd.DataFrame(annual), "annual"),
        (pd.DataFrame(checks), "checks"),
        (pd.DataFrame(monthly), "orders"),
        (pd.concat(blocks), "resampling"),
        (pd.DataFrame(settle), "payments"),
        (pd.DataFrame(missing), "blocked"),
    ):
        put(v, k + ".csv")
    view = grid[(grid.code.eq(PRIMARY) & grid.bps.eq(25)) | grid.code.eq(refname)]
    print(
        p.universe,
        when,
        "25bp",
        [
            (t.code, round(t.cagr * 100, 2), round(t.drawdown * 100, 2))
            for t in view.itertuples()
        ],
        flush=True,
    )


def decide():
    rows = []
    for key in RANGES:
        for model in [s.code for s in TRIALS]:
            conditions = {}
            for period in PERIODS:
                df = pd.read_csv(OUT / key / (period + "_grid.csv"))
                market = df[df.code == "US"].iloc[0]
                for b in (10, 25):
                    trial = df[(df.code == model) & (df.bps == b)].iloc[0]
                    label = period + "_" + str(b) + "_"
                    conditions[label + "target"] = trial.cagr >= 0.20
                    conditions[label + "ahead"] = trial.cagr > market.cagr
                    if period == "linked" and b == 25:
                        conditions["risk"] = trial.drawdown <= min(
                            0.40, market.drawdown + 0.05
                        )
                        conditions["most_years"] = str(trial.majority) == "True"
                        conditions["omit_best"] = str(trial.omit_best) == "True"
            for k, v in conditions.items():
                rows.append(
                    dict(
                        universe=key,
                        code=model,
                        primary=key == "broad" and model == PRIMARY,
                        test=k,
                        passed=bool(v),
                    )
                )
            print(
                key,
                model,
                "passed",
                sum(conditions.values()),
                len(conditions),
                flush=True,
            )
    save(pd.DataFrame(rows), OUT / "decision.csv")


def evaluate(key):
    p = panel(key)
    reg = register()
    for period, pair in PERIODS.items():
        write_period(p, period, *pair, reg)


if __name__ == "__main__":
    for key in sys.argv[1:] or RANGES:
        if key != "check":
            evaluate(key)
    if not sys.argv[1:] or "check" in sys.argv[1:]:
        decide()
