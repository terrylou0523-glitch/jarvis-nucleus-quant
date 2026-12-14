"""Locked comparisons, diagnostics on the named strategies, and explicit promotion decision."""

import sys

import numpy as np
import pandas as pd
from exits import MODELS, NOMINEES, evidence, simulate
from inference import bootstrap, consistent
from quotes11 import INDEX, NDX, NPORT, OUT, SP, START, US, panel
from sleeves import Fund, by_year, performance

COSTS = (10, 25)


def periods(u):
    if u == US:
        return dict(linked=(1995, 2024), first=(1995, 2005), later=(2006, 2024))
    a = dict(linked=(START[u], 2026))
    if u == SP:
        a.update(first=(2012, 2019), later=(2020, 2026))
    a["recent"] = (2025, 2026)
    return a


def reference(p, k, first, last):
    lo = int(p.ypos[first][0])
    hi = int(p.ypos[last][-1]) + 1
    z = p.bench[k][lo:hi]
    if not np.all(np.isfinite(z) & (z > 0)):
        return None
    arr = z / z[0]
    return Fund(lo, hi, arr, arr, *[np.zeros_like(arr) for _ in range(3)], {})


def gap_returns(p, s, bps, until):
    dates = np.array(sorted(s.orders.keys()))
    dates = np.array([h for h in dates if s.orders[h][0] == "month"])
    rows = []
    for h, j, w in s.sales:
        after = dates[dates > h]
        z = int(after[0]) if len(after) else None
        valid = (
            z is not None
            and z < until
            and np.all(p.tradeable[h : z + 1, j])
            and np.all(np.isfinite(p.returns[h + 1 : z + 1, j]))
        )
        if valid:
            cash = np.prod(1.0 + p.bills[h + 1 : z + 1])
            stock = np.prod(1.0 + p.returns[h + 1 : z + 1, j])
        else:
            cash = stock = np.nan
        rows.append(
            dict(
                trade=p.days[h],
                asset=p.labels[j],
                weight=w,
                next_trade=p.days[z] if z else None,
                measurable=valid,
                to_rebalance=stock - 1,
                bills=cash - 1,
                difference=cash - stock,
                fee_only_at_sale=(1.0 - bps / 10000) * cash - stock,
            )
        )
    return rows


def save(df, path):
    if not len(df):
        return
    df.to_csv(
        path,
        index=False,
        float_format="%.12g",
        compression={"method": "gzip", "mtime": 1}
        if str(path).endswith("gz")
        else None,
    )


def write_period(p, when, start, end, reg):
    base = OUT / p.universe

    def put(df, f):
        save(df, base / (when + "_" + f))

    refname = INDEX[p.universe]
    funds = {}
    rows = []
    annual = []
    checks = []
    monthly = []
    sales = []
    stresses = []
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
        for spec in MODELS:
            code = spec.code
            x, s = simulate(p, spec, start, end, bp, reg, detail=True)
            append(code, bp, x, s)
            meta = dict(code=code, bps=bp)
            if p.universe == US:
                for fallback in (0.0, 1.0):
                    u, _ = simulate(
                        p, spec, start, end, bp, reg, fallback=fallback, fixed=s.orders
                    )
                    stresses.append(
                        dict(**meta, recovery=fallback, **performance(p, u))
                    )
            if bp == 25:
                for r in s.monthly:
                    monthly.append(dict(**meta, **r))
                for r in gap_returns(p, s, bp, x.hi):
                    sales.append(dict(**meta, **r))
            if code not in NOMINEES:
                continue
            sample[code] = x.ret
            ref = performance(p, funds[code.split("-")[0] + "-00_" + str(bp)])
            dfs = gap_returns(p, s, bp, x.hi)
            seen = [r for r in dfs if r["measurable"]]
            ig = max((j for j in x.pnl if j != p.spy), key=x.pnl.get, default=None)
            rr = dict(
                **meta,
                **consistent(by_year(p, x), by_year(p, funds[refname])),
                best_asset=p.labels[ig] if ig is not None else None,
                exit_count=len(dfs),
                measured=len(seen),
                beat_stock=sum(r["difference"] > 0 for r in seen),
                mean_exit=np.mean([r["difference"] for r in seen]) if seen else None,
                median_exit=np.median([r["difference"] for r in seen])
                if seen
                else None,
                baseline=ref["cagr"],
                baseline_dd=ref["drawdown"],
                cagr_diff=rows[-1]["cagr"] - ref["cagr"],
                dd_diff=rows[-1]["drawdown"] - ref["drawdown"],
            )
            for k, kw in [
                ("one_day_later", dict(delay=1)),
                ("no_interest", dict(no_cash=True)),
                ("omit_top", dict(exclude=ig)),
            ]:
                f, w = simulate(p, spec, start, end, bp, reg, fixed=s.orders, **kw)
                m = performance(p, f)
                rr[k] = m["cagr"]
                rr[k + "_dd"] = m["drawdown"]
                rr[k + "_unknown"] = sum(not a["verified"] for a in w.receipts)
            checks.append(rr)
        z = bootstrap(pd.DataFrame(sample), rows[0]["years"])
        z["bps"] = bp
        for k in ["excess", "target"]:
            z[k + "_p178"] = np.minimum(1.0, 178 * z[k + "_p"])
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
        (pd.DataFrame(sales), "exits"),
        (pd.DataFrame(stresses), "recovery"),
        (pd.concat(blocks), "resampling"),
        (pd.DataFrame(settle), "payments"),
        (pd.DataFrame(missing), "blocked"),
    ):
        put(v, k + ".csv")
    view = grid[(grid.code.isin(NOMINEES) & grid.bps.eq(25)) | grid.code.eq(refname)]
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
    reg = evidence(p)
    for k, v in periods(key).items():
        write_period(p, k, *v, reg)


def decide():
    def pick(key, k, code, bp=25):
        a = pd.read_csv(OUT / key / (k + "_grid.csv"))
        return a[(a.code == code) & (a.bps == bp)].iloc[0]

    test = []
    for model in NOMINEES:
        checks = {}
        for b in COSTS:
            for period in ["linked", "first", "later"]:
                r = pick(SP, period, model, b)
                s = pick(SP, period, "SPY", 0)
                label = f"{period}_{b}_"
                checks[label + "wins"] = bool(r.cagr > s.cagr)
                checks[label + "priced"] = r.unknown == 0
                if period != "first":
                    checks[label + "target"] = r.cagr >= 0.20
                    if b == 25:
                        checks[label + "risk"] = r.drawdown <= min(
                            0.40, s.drawdown + 0.05
                        )
                if period == "linked":
                    checks[label + "majority"] = str(r.majority) == "True"
                    checks[label + "omit_best"] = str(r.omit_best) == "True"
            checks["transfer_" + str(b)] = any(
                pick(key, "linked", model, b).cagr
                > pick(key, "linked", INDEX[key], 0).cagr
                for key in [NDX, NPORT]
            )
        for k, v in checks.items():
            test.append(dict(code=model, test=k, passed=v))
        print(
            "Performance tests met:",
            model,
            all(checks.values()),
            "Failed:",
            [k for k, v in checks.items() if not v],
            flush=True,
        )
    save(pd.DataFrame(test), OUT / "decision.csv")


if __name__ == "__main__":
    for key in sys.argv[1:] or START:
        if key != "check":
            evaluate(key)
    if not sys.argv[1:] or "check" in sys.argv[1:]:
        decide()
