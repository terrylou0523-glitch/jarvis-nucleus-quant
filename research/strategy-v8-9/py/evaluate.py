"""Score frozen candidates, report all controls, then apply the same gate to the locked names only."""

import gc
import hashlib
import sys

import numpy as np
import pandas as pd
from control import COSTS, OUTPUT, target, universe
from freeze import check, months
from inference import bootstrap, consistent
from ledger import run
from market import Tape
from scores import dump, metrics, yearly
from verify import audit

PERIODS = [("test", 1995, 2005), ("transfer", 2006, 2024), ("linked", 1995, 2024)]


def tag(x):
    return hashlib.sha256(("US-common-" + str(x)).encode()).hexdigest()[:12]


def folder(ver):
    return OUTPUT / f"validation{ver}"


def gate(ver, locked, periods):
    train = pd.read_csv(target(ver) / "choices.csv")
    walk = pd.read_csv(target(ver) / "walk.csv")
    tests = []
    for c in locked:
        cond = {
            "dev": train.loc[(train.code == c) & (train.cutoff == 1994), "total"].item()
            > 0,
            "walk": walk.loc[(walk["style"] == c[0]) & (walk.bps == 25), "total"].item()
            > 0,
        }
        for window, (data, consistency) in periods.items():
            for cost in COSTS:
                t = data[c, cost]
                us = data["US", cost]
                if window != "transfer":
                    cond[f"{window}_{cost}_20"] = t["cagr"] >= 0.20
                if window != "linked":
                    cond[f"{window}_{cost}_excess"] = t["cagr"] > us["cagr"]
                    cond[f"{window}_{cost}_risk"] = t["drawdown"] <= min(
                        0.40, us["drawdown"] + 0.05
                    )
            if window != "linked":
                for key in ["majority", "omit_best"]:
                    cond[window + "_" + key] = consistency[c][key]
        tests.append(
            dict(
                code=c,
                numeric_pass=all(cond.values()),
                failed="|".join(k for k, v in cond.items() if not v),
                **cond,
            )
        )
    dump(tests, folder(ver) / "gates.csv")
    return tests


def measure(p, slower, ver, locked, era, first, last):
    rooms = folder(ver) / era
    rooms.mkdir(exist_ok=True, parents=True)
    _, models, all_sets = universe(ver)
    grid = []
    study = []
    calendar = []
    audit_rows = []
    sens = []
    states = []
    instruct = []
    anomalies = []
    attrib = []
    horizon = (p.dates[p.ypos[last][-1]] - p.dates[p.ypos[first][0]]).astype(
        int
    ) / 365.2425
    headers = p.days[p.ypos[first][0] : p.ypos[last][-1] + 1]
    paired = {c: {} for c in COSTS}
    daily = {}
    table = {}
    annuals = {}
    comparison = sorted({code[:-1] + "N" for code in locked})

    def store(c, cost, r, result=None):
        x = metrics(p, first, last, r, result)
        n = yearly(p, first, last, r)
        table[c, cost] = x
        annuals[c, cost] = n
        grid.append(
            dict(code=c, selected=c in locked, candidate=c in models, bps=cost, **x)
        )
        calendar.extend(
            {"code": c, "bps": cost, "year": year, "ret": v} for year, v in n.items()
        )
        if c in locked or result is None:
            paired[cost][c] = r
        if c in locked or c in comparison or result is None:
            daily[f"{c}_{cost}"] = np.cumprod(1 + r)

    for c in ("US", "SPY", "QQQ"):
        ret = p.baseline(c, first, last)
        if ret is not None:
            for cost in COSTS:
                store(c, cost, ret)
    for c in all_sets:
        for cost in COSTS:
            v = run(p, c, first, last, cost, detail=True)
            store(c, cost, v.ret, v)
            if c in locked:
                audit_rows.append(audit(p, c, first, last, cost, v))
            if cost != 25:
                continue
            loss = sum(label == "terminal_loss" for _, _, label, _ in v.exceptions)
            for h in [1.0, 0.30, 0.0]:
                other = (
                    v
                    if h == 1.0 or not loss
                    else run(p, c, first, last, cost, haircut=h)
                )
                study.append(
                    dict(
                        code=c,
                        bps=cost,
                        haircut=h,
                        losses=loss,
                        stale=v.stale,
                        missing=v.missing,
                        **metrics(p, first, last, other.ret, other),
                    )
                )
            if c not in locked:
                continue
            best = max(v.pnl, key=v.pnl.get)
            for pos, value in v.pnl.items():
                attrib.append(
                    {
                        "code": c,
                        "security": tag(p.ids[pos]),
                        "gross_pnl": value,
                        "top": best == pos,
                    }
                )
            for label, z in [
                ("base", v),
                ("delay", run(p, c, first, last, cost, delay=1, fixed=v.schedule)),
                (
                    "remove_top",
                    run(p, c, first, last, cost, exclude=best, fixed=v.schedule),
                ),
                ("cash_zero", run(p, c, first, last, cost, zero_rates=True)),
                ("extra_lag", run(slower, c, first, last, cost)),
            ]:
                sens.append(
                    dict(
                        code=c,
                        variant=label,
                        top=tag(p.ids[best]),
                        bps=cost,
                        **metrics(p, first, last, z.ret, z),
                    )
                )
            earned_in = np.r_[v.bull[0], v.bull[:-1]]
            for flag in [True, False]:
                mask = earned_in == flag
                states.append(
                    {
                        "code": c,
                        "regime": "bull" if flag else "bear",
                        "days": mask.sum(),
                        "gross_return": np.prod(1 + v.ret[mask]) - 1,
                        "market": np.prod(1 + paired[25]["US"][mask]) - 1,
                        "avg_cash_after": v.cash[mask].mean() if mask.any() else None,
                    }
                )
            for (
                signal,
                trade,
                model,
                bull,
                goal,
                values,
                money,
                traded,
                fee,
            ) in v.ledger:
                assert signal < trade
                instruct.append(
                    {
                        "code": c,
                        "signal": signal,
                        "close": trade,
                        "bull": bull,
                        "targets": len(goal),
                        "filled": len(values),
                        "net_equity": money + sum(values.values()),
                        "cash": money,
                        "turnover_dollars": traded,
                        "cost": fee,
                        "slate": " ".join(tag(p.ids[t]) for t in goal),
                    }
                )
            anomalies.extend(
                {"code": c, "date": d, "security": tag(t), "status": s, "amount": x}
                for d, t, s, x in v.exceptions
            )
    dump(grid, rooms / "grid.csv")
    dump(calendar, rooms / "annual.csv")
    dump(study, rooms / "recoveries.csv")
    dump(audit_rows, rooms / "independent.csv")
    dump(sens, rooms / "sensitivity.csv")
    dump(states, rooms / "regimes.csv")
    dump(instruct, rooms / "trades.csv")
    dump(attrib, rooms / "contribution.csv")
    dump(
        pd.DataFrame(
            anomalies, columns=["code", "date", "security", "status", "amount"]
        ),
        rooms / "exceptions.csv",
    )
    pd.DataFrame(daily, index=headers).to_csv(
        rooms / "equity.csv.gz",
        index_label="date",
        compression={"method": "gzip", "mtime": 0},
        float_format="%.12g",
    )
    z = {c: consistent(annuals[c, 25], annuals["US", 25]) for c in all_sets}
    dump([dict(code=c, **v) for c, v in z.items()], rooms / "consistency.csv")
    for cost, paths in paired.items():
        d = pd.DataFrame(paths, index=headers)
        assert np.isfinite(d.to_numpy()).all()
        dump(bootstrap(d, horizon), rooms / f"bootstrap_{cost}.csv")
    print(
        ver,
        era,
        [
            (c, round(table[c, 25]["cagr"], 4), round(table[c, 25]["drawdown"], 4))
            for c in locked + ["US", "SPY"]
            if (c, 25) in table
        ],
        flush=True,
    )
    return table, z


def evaluate(ver):
    check()
    selected = months(ver)
    print("locked", ver, selected, flush=True)
    base = folder(ver)
    base.mkdir(parents=True, exist_ok=True)
    p = Tape(1995, 2024, version=ver)
    p.indicators(base)
    slower = Tape(1995, 2024, extra=1, version=ver)
    assert p.days == slower.days
    assert all(
        r["reference"][0] > t["reference"][0] and r["reference"][1] > t["reference"][1]
        for r, t in zip(p.rows, slower.rows, strict=True)
    )
    reports = {
        e: measure(p, slower, ver, selected, e, start, stop)
        for e, start, stop in PERIODS
    }
    tests = gate(ver, selected, reports)
    print(
        "passed numerically",
        [row["code"] for row in tests if row["numeric_pass"]],
        flush=True,
    )
    del p, slower
    gc.collect()


if __name__ == "__main__":
    evaluate(int(sys.argv[1]))
