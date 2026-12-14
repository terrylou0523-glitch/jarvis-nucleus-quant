"""Evaluate the predeclared six implementation cells, including every control."""

import os
from pathlib import Path

import numpy as np
import pandas as pd
from inference import bootstrap
from market import Tape
from payout import register
from sleeves import (
    COSTS,
    LABELS,
    NOMINEE,
    all_six,
    bench,
    by_year,
    performance,
    robustness,
)

HERE = Path(__file__).resolve().parent.parent
ROOT = HERE / "out"
BASE = Path(os.getenv("V8_HOME", str(HERE.parent / "strategy-v8-9"))).resolve()


def evaluate(
    p, first, last, period, universe, notes, fallback, market, benchmarks, pre=False
):
    z = ROOT / universe
    z.mkdir(exist_ok=True, parents=True)
    stats = []
    annual = []
    check = []
    returns = {}
    equity = {}
    instructions = []
    unresolved = []
    contributions = []
    for name in benchmarks:
        f = bench(p, name, first, last)
        if f is None:
            continue
        stats.append(dict(code=name, bps=0, events=0, unknown=0, **performance(p, f)))
        annual.extend(
            {"code": name, "bps": 0, "year": y, "ret": r}
            for y, r in by_year(p, f).items()
        )
        returns[name] = f.ret
        equity[name] = f.nav
        if name == market:
            reference = f
    for bp in COSTS:
        funds, logs, orders = all_six(p, first, last, bp, notes, fallback=fallback)
        assert set(LABELS) == set(funds) and reference is not None
        sampled = dict(returns)
        for name, x in funds.items():
            assert np.allclose(np.cumprod(1 + x.ret), x.nav, rtol=1e-11)
            nt = len({(r["day"], r["security"]) for r in logs[name]})
            misses = {
                (r["day"], r["security"])
                for r in logs[name]
                if r["source"] == "unverified"
            }
            stats.append(
                dict(
                    code=name,
                    bps=bp,
                    events=nt,
                    unknown=len(misses),
                    **performance(p, x),
                )
            )
            annual.extend(
                {"code": name, "bps": bp, "year": y, "ret": r}
                for y, r in by_year(p, x).items()
            )
            equity[name + "_" + str(bp)] = x.nav
            sampled[name] = x.ret
            if not pre and bp == 25:
                if name in [NOMINEE, "A100"]:
                    check.append(
                        dict(
                            code=name,
                            bps=bp,
                            **robustness(
                                p,
                                first,
                                last,
                                name,
                                bp,
                                notes,
                                orders,
                                funds,
                                reference,
                                fallback,
                            ),
                        )
                    )
                    contributions.extend(
                        {
                            "code": name,
                            "security": p.labels[k] if hasattr(p, "labels") else str(k),
                            "net_dollars": v,
                        }
                        for k, v in x.pnl.items()
                    )
                unresolved.extend(
                    {"code": name, "day": d, "security": s} for d, s in sorted(misses)
                )
        if not pre:
            horizon = stats[-1]["years"]
            v = pd.DataFrame(
                {
                    ("US" if n == market else n): r
                    for n, r in sampled.items()
                    if n in LABELS or n == market
                }
            )
            bs = bootstrap(v, horizon)
            for kind in ("target", "excess"):
                bs[kind + "_p166"] = np.minimum(bs[kind + "_p"] * 166, 1)
            bs.to_csv(z / f"{period}_bs_{bp}.csv", index=False, float_format="%.12g")
        if bp == 25:
            for t, (w, bull) in orders.items():
                if t + 1 >= len(p.days):
                    continue
                instructions.append(
                    {
                        "signal": p.signals[t]["signal"],
                        "first": p.days[t],
                        "second": p.days[t + 1],
                        "bull": bool(bull),
                        "positions": len(w),
                        "target_s90": sum(w.values()) * 0.9,
                        "ranked": " ".join(str(p.labels[t]) for t in w),
                    }
                )
    data = pd.DataFrame(stats)
    data.insert(0, "period", period)
    data.insert(1, "universe", universe)
    data.insert(2, "fallback", fallback)
    data.to_csv(z / (period + "_grid.csv"), index=False, float_format="%.12g")
    pd.DataFrame(annual).to_csv(
        z / (period + "_annual.csv"), index=False, float_format="%.12g"
    )
    if not pre:
        pd.DataFrame(check).to_csv(
            z / (period + "_checks.csv"), index=False, float_format="%.12g"
        )
        pd.DataFrame(equity, index=p.days[reference.lo : reference.hi]).to_csv(
            z / (period + "_equity.csv.gz"),
            index_label="date",
            float_format="%.12g",
            compression={"method": "gzip", "mtime": 0},
        )
        pd.DataFrame(instructions).to_csv(
            z / (period + "_orders.csv"), index=False, float_format="%.12g"
        )
        pd.DataFrame(contributions).to_csv(
            z / (period + "_pnl.csv"), index=False, float_format="%.12g"
        )
        pd.DataFrame(unresolved, columns=["code", "day", "security"]).to_csv(
            z / (period + "_missing.csv"), index=False
        )
    print(
        universe,
        period,
        [
            (k, round(a.cagr * 100, 2), round(a.drawdown * 100, 2), a.unknown)
            for k, a in [
                (r.code, r)
                for r in data[
                    (data.bps == 25) & data.code.isin(["A100", "S90"])
                ].itertuples()
            ]
        ],
        flush=True,
    )
    return data


def main():
    from evaluate import tag

    os.chdir(BASE)
    for first, last, segment in [(1995, 2024, "post"), (1970, 1994, "pre")]:
        p = Tape(first, last, version=8)
        p.labels = [tag(i) for i in p.ids]
        if segment == "post":
            regs = register()
            for a, b, k in [
                (1995, 2005, "first"),
                (2006, 2024, "later"),
                (1995, 2024, "linked"),
            ]:
                evaluate(p, a, b, k, "history", regs, 0.70, "US", ["US", "SPY", "QQQ"])
                if k == "linked":
                    old = pd.read_csv("settlement/out/equity_v8_25.csv.gz").ML12J
                    new = pd.read_csv(ROOT / "history/linked_equity.csv.gz").A100_25
                    assert np.allclose(old, new, rtol=2e-10, atol=2e-11)
        else:
            for a, b, k in [(1970, 1979, "early"), (1980, 1994, "dev")]:
                for label, ret in [("lost", 0.0), ("partial", 0.70), ("flat", 1.0)]:
                    evaluate(
                        p,
                        a,
                        b,
                        k + "_" + label,
                        "history",
                        {},
                        ret,
                        "US",
                        ["US"],
                        pre=True,
                    )
        del p


if __name__ == "__main__":
    main()
