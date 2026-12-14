"""Diagnostics for all three ex-post 20% hits. These are not V6 release candidates."""

import pandas as pd
from config import OUT, END, START
from panel import Prices
from execution import run, stats, annual
from verify import checks
from evaluate import gate, open_lock


def report():
    locked = open_lock()
    output = OUT / "diagnostic"
    output.mkdir(exist_ok=True)
    z = pd.read_csv(OUT / "validation/grid.csv")
    winner = z[~z.code.isin(locked) & (z.bps == 25) & (z.cagr >= 0.20)]
    names = sorted(winner.code)
    x = Prices(END).prepare()
    checks(x, names, 2020, 2026).to_csv(output / "replay.csv", index=False)
    rows = []
    summary = []
    annuals = []
    effect = []
    bench = [run(x, "SPY", 2020, 2026, c).frame for c in (10, 25)]
    for n in names:
        n0 = run(x, n, 2020, 2026, 10)
        s = run(x, n, 2020, 2026, 25, debug=True)
        perf = stats(s.frame)
        assert abs(perf["cagr"] - winner.loc[winner.code == n, "cagr"].iloc[0]) < 1e-10
        sched = {r["signal"]: r["target"] for r in s.trades}
        primary = max(s.contrib, key=s.contrib.get)
        print(n, "largest", primary, sorted(s.contrib.items(), key=lambda x: -x[1])[:4])
        for cost in (10, 25):
            for variant, r in [
                ("original", run(x, n, 2020, 2026, cost)),
                ("one_more_open", run(x, n, 2020, 2026, cost, delay=1)),
                (
                    "remove_" + primary,
                    run(x, n, 2020, 2026, cost, excluded=primary, fixed=sched),
                ),
                ("since_2012", run(x, n, 2012, 2026, cost)),
                ("2017_2019", run(x, n, 2017, 2019, cost)),
            ]:
                q = stats(r.frame)
                rows.append(dict(code=n, variant=variant, bps=cost, **q))
                if cost == 25:
                    print(variant, round(q["cagr"], 4), round(q["drawdown"], 4))
                if variant == "since_2012":
                    for y, ret in annual(r.frame).items():
                        annuals.append((n, cost, y, ret))
        d = gate(n, n0.frame, s.frame, *bench, 0, 0)
        for k in ["passes", "pass_walk", "pass_development", "failed"]:
            d.pop(k)
        summary.append(d)
        for k, v in s.contrib.items():
            effect.append((n, k, v))
    pd.DataFrame(rows).to_csv(output / "sensitivity.csv", index=False)
    pd.DataFrame(summary).to_csv(output / "consistency.csv", index=False)
    pd.DataFrame(annuals, columns=["code", "bps", "period", "return"]).to_csv(
        output / "annual_linked.csv", index=False
    )
    pd.DataFrame(effect, columns=["code", "asset", "contribution"]).to_csv(
        output / "attribution.csv", index=False
    )


if __name__ == "__main__":
    report()
