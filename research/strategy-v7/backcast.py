"""Re-run all three registered names without re-fitting."""

import numpy as np
import pandas as pd
from evaluate import gate
from execution import annual, run, stats
from prepare import BEGIN, END, OUT, prepare
from resample import sample
from verify import checks

CANDIDATES = ["A106J", "A106T", "B206T"]
NAMES = CANDIDATES + ["SPY", "QQQ"]


def run_all():
    p0 = prepare()
    p = prepare("corrections.csv")
    assert min(p.dates[i] for i in p.signals) == BEGIN
    assert p.dates[-1] == END
    assert len(p.signals) == 72
    assert p0.coverage[["date", "roster", "quoted", "eligible"]].equals(
        p.coverage[["date", "roster", "quoted", "eligible"]]
    )
    changes = []
    for k, ranking in sorted(p.rankings.items()):
        i, g, _ = k
        changes.append(
            (
                p.dates[i],
                g,
                len(set(ranking[:6]) - set(p0.rankings[k][:6])),
                ranking[:6] != p0.rankings[k][:6],
            )
        )
    pd.DataFrame(
        changes, columns=["date", "group", "changes_first_6", "rank_diff"]
    ).to_csv(OUT / "rank_changes.csv", index=False)
    rows = []
    years = []
    rolls = []
    trades = []
    events = []
    attrib = []
    returns = {10: {}, 25: {}}
    paths = []
    reports = {}
    for name in NAMES:
        for c in [10, 25]:
            s = run(p, name, 2006, 2011, c, debug=True)
            assert all(d["signal"] < d["open"] for d in s.trades)
            reports[name, c] = s.frame
            ret = s.frame.ret
            gross = (1 + ret).groupby(ret.index.str[:7]).prod()
            assert len(gross) == 72
            rolling = np.expm1(np.log(gross).rolling(36).sum().dropna() / 3)
            assert len(rolling) == 37
            for month, val in rolling.items():
                rolls.append((name, c, month, val))
            for year, val in annual(s.frame).items():
                years.append((name, c, year, val))
            returns[c][name] = ret
            paths.append(s.frame[["close"]].rename(columns={"close": f"{name}_{c}"}))
            if c == 25:
                for r in s.trades:
                    trades.append(
                        (
                            name,
                            r["signal"],
                            r["open"],
                            r["state"],
                            r["turnover"] / r["nav"],
                            r["fee"] / r["nav"],
                            "|".join(r["target"]),
                            "|".join(r["missing"]),
                        )
                    )
                for key, value in s.contrib.items():
                    attrib.append((name, key, value))
            assert all(r[2] != "writeoff" for r in s.events), s.events
            events.extend((name, c, *r) for r in s.events)
            tests = {"checked": s}
            if name in CANDIDATES:
                best = max(s.contrib, key=s.contrib.get)
                fixed = {r["signal"]: r["target"] for r in s.trades}
                tests.update(
                    {
                        "unreconciled": run(p0, name, 2006, 2011, c),
                        "one_more_open": run(p, name, 2006, 2011, c, delay=1),
                        "remove_" + best: run(
                            p, name, 2006, 2011, c, excluded=best, fixed=fixed
                        ),
                    }
                )
            for label, item in tests.items():
                rows.append(dict(code=name, bps=c, variant=label, **stats(item.frame)))
            assert all(k["signal"] < k["open"] for k in s.trades)
            assert len(s.trades) == (72 if name in CANDIDATES else 1)
    for c, series in returns.items():
        sample(pd.DataFrame(series)).to_csv(OUT / f"bootstrap_{c}.csv", index=False)
    results = []
    for name in CANDIDATES:
        # V6 values for walk/dev are not used here, this is a pure six-year replication.
        x = gate(
            name,
            reports[name, 10],
            reports[name, 25],
            reports["SPY", 10],
            reports["SPY", 25],
            1,
            1,
        )
        x["replicates_numerically"] = x.pop("passes")
        x.pop("pass_walk")
        x.pop("pass_development")
        results.append(x)
    pd.DataFrame(results).to_csv(OUT / "gates.csv", index=False)
    pd.DataFrame(rows).to_csv(OUT / "summary.csv", index=False)
    pd.DataFrame(years, columns=["code", "bps", "period", "return"]).to_csv(
        OUT / "annual.csv", index=False
    )
    pd.DataFrame(rolls, columns=["code", "bps", "month", "cagr"]).to_csv(
        OUT / "rolling.csv", index=False
    )
    pd.DataFrame(
        trades,
        columns=[
            "code",
            "signal",
            "open",
            "state",
            "turnover",
            "fee_rate",
            "targets",
            "missing",
        ],
    ).to_csv(OUT / "instructions.csv", index=False)
    pd.DataFrame(
        events, columns=["code", "bps", "date", "asset", "status", "value"]
    ).to_csv(OUT / "events.csv", index=False)
    pd.DataFrame(attrib, columns=["code", "asset", "contribution"]).to_csv(
        OUT / "attribution.csv", index=False
    )
    pd.concat(paths, axis=1).to_csv(
        OUT / "paths.csv.gz", compression={"method": "gzip", "mtime": 0}
    )
    checks(p, NAMES, 2006, 2011).to_csv(OUT / "replay.csv", index=False)
    x = pd.DataFrame(rows)
    print(
        x[(x.variant == "checked") | (x.bps == 25)][
            ["code", "bps", "variant", "cagr", "drawdown"]
        ]
        .round(5)
        .to_string(index=False)
    )
    print(pd.DataFrame(results)[["code", "wins", "failed"]].to_string(index=False))


if __name__ == "__main__":
    run_all()
