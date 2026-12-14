"""All pre-specified portfolio paths, robustness checks and decision gates."""

import sys

import numpy as np
import pandas as pd
from evaluate11 import COSTS, reference, save
from events13 import FIRST, NPORT, OUT, PAST, REF, SP, panel
from inference import bootstrap, consistent
from sleeves import by_year, performance
from trade13 import PRIMARY, SPECS, docs, periods, trade


def write_period(p, when, start, end, reg):
    base = OUT / p.universe

    def put(df, f):
        save(df, base / (when + "_" + f))

    refname = REF[p.universe]
    funds = {}
    rows = []
    annual = []
    checks = []
    monthly = []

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
        for spec in SPECS:
            code = spec.code
            x, s = trade(p, spec, start, end, bp, reg, detail=True)
            append(code, bp, x, s)
            meta = dict(code=code, bps=bp)
            assert rows[-1]["unknown"] == 0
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
                assert not rr[k + "_unknown"]
            checks.append(rr)
        z = bootstrap(pd.DataFrame(sample), rows[0]["years"])
        z["bps"] = bp
        for k in ["excess", "target"]:
            z[k + "_p190"] = np.minimum(1.0, 190 * z[k + "_p"])
        blocks.append(z)
    days = p.days[funds[refname].lo : funds[refname].hi]
    put(
        pd.DataFrame({"date": days, **{k: v.nav for k, v in funds.items()}}),
        "equity.csv.gz",
    )
    grid = pd.DataFrame(rows)
    for v, k in (
        (grid, "grid"),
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


def evaluate(key):
    p = panel(key)
    reg = docs(key)
    for k, v in periods(key).items():
        write_period(p, k, *v, reg)


def decide():
    def pick(key, k, code, bp):
        a = pd.read_csv(OUT / key / (k + "_grid.csv"))
        return a[(a.code == code) & (a.bps == bp)].iloc[0]

    verdict = []
    for code in [s.code for s in SPECS]:
        checks = {}
        for b in COSTS:
            for key in (PAST, NPORT):
                r = pick(key, "linked", code, b)
                bench = pick(key, "linked", REF[key], 0)
                label = f"{key}_{b}_"
                checks[label + "ahead"] = r.cagr > bench.cagr
                checks[label + "target"] = r.cagr >= 0.2
                checks[label + "priced"] = r.unknown == 0
                checks[label + "majority"] = str(r.majority) == "True"
                checks[label + "omit_best"] = str(r.omit_best) == "True"
                if b == 25:
                    checks[label + "risk"] = r.drawdown <= min(
                        0.4, bench.drawdown + 0.05
                    )
            checks["transfer_" + str(b)] = any(
                pick(SP, k, code, b).cagr > pick(SP, k, REF[SP], 0).cagr
                for k in ["linked", "late"]
            )
        for k, v in checks.items():
            verdict.append(
                dict(code=code, primary=code == PRIMARY, test=k, passed=bool(v))
            )
        print(
            code, "meets", sum(checks.values()), "/", len(checks), "checks.", flush=True
        )
    save(pd.DataFrame(verdict), OUT / "decision.csv")


if __name__ == "__main__":
    for key in sys.argv[1:] or FIRST:
        if key != "check":
            evaluate(key)
    if not sys.argv[1:] or "check" in sys.argv[1:]:
        decide()
