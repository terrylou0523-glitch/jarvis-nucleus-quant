"""Open the pre-specified 2020+ history only after checking the frozen fit and implementation."""

import json
from pathlib import Path

import numpy as np
import pandas as pd
from config import DATA, END, MODELS, OUT, START, TRAIN_END, neighbours
from execution import annual, records, run, stats
from fit import sha
from panel import Prices
from resample import sample
from verify import checks


def gate(code, normal, stress, spyn, spys, walk, dev):
    a = annual(stress)
    bench = annual(spys)
    gap = {y: a[y] - bench[y] for y in a}
    best = max(gap, key=gap.get)
    other = np.prod([1 + v for y, v in a.items() if y != best]) - 1
    spy_other = np.prod([1 + v for y, v in bench.items() if y != best]) - 1
    n, s, sn, ss = map(stats, [normal, stress, spyn, spys])
    cap_n = min(0.40, sn["drawdown"] + 0.05)
    cap_s = min(0.40, ss["drawdown"] + 0.05)
    conditions = dict(
        development=dev > 0,
        walk=walk > 0,
        normal=n["cagr"] >= 0.20,
        stress=s["cagr"] >= 0.20,
        beat_normal=n["cagr"] > sn["cagr"],
        beat_stress=s["cagr"] > ss["cagr"],
        risk_normal=n["drawdown"] <= cap_n,
        risk_stress=s["drawdown"] <= cap_s,
        consistency=sum(v > 0 for v in gap.values()) >= 4,
        omit_best=other > spy_other,
    )
    return {
        "code": code,
        "passes": all(conditions.values()),
        "wins": sum(v > 0 for v in gap.values()),
        "best_excess_year": best,
        "remaining_total": other,
        "spy_remaining_total": spy_other,
        "risk_limit": cap_s,
        "failed": "|".join(k for k, v in conditions.items() if not v),
        **{"pass_" + k: bool(v) for k, v in conditions.items()},
    }


def rolling(x):
    # Full calendar months only. The partial launch month is excluded.
    periods = x.index.str[:7]
    gross = (1 + x.ret).groupby(periods).prod().iloc[:-1]
    total = np.log(gross).rolling(36).sum().dropna()
    return np.expm1(total / 3)


def open_lock():
    folder = OUT / "training"
    lock = json.loads((folder / "lock.json").read_text())
    assert lock["cutoff"] == TRAIN_END and lock["archive_sha256"] == sha(
        DATA / "prices.npz"
    )
    assert all(sha(folder / k) == v for k, v in lock["files"].items())
    for name, h in json.loads((folder / "source_lock.json").read_text()).items():
        path = Path(__file__).parent / name if name.endswith(".py") else DATA / name
        if sha(path) != h:
            raise ValueError("Changed input or code: " + name)
    return list(lock["choices"]["2020"].values())


def evaluate():
    codes = open_lock()
    sealed = OUT / "validation"
    sealed.mkdir(exist_ok=True)
    print("locked", codes, flush=True)
    p = Prices(END).prepare()
    p.evidence(sealed)
    # Building the longer panel may not change any old rank, count or regime.
    old = pd.read_csv(OUT / "training" / "rank_audit.csv")
    current = pd.read_csv(sealed / "rank_audit.csv")
    pd.testing.assert_frame_equal(old, current.iloc[: len(old)])
    held = {}
    all_stats = []
    all_years = []
    trade_record = []
    gaps = []
    paths = []
    rolling_rows = []
    holdings = []
    settlement = records(2026)

    def save(data, name):
        pd.DataFrame(data).to_csv(
            sealed / (name + ".csv"), index=False, float_format="%.12g"
        )

    for code in [*MODELS, "SPY", "QQQ", "V4E"]:
        for bps in (10, 25):
            z = run(p, code, 2020, 2026, bps, debug=True, settlements=settlement)
            held[code, bps] = z
            f = z.frame
            metrics = stats(f)
            r = rolling(f)
            all_stats.append(
                dict(
                    code=code,
                    selected=code in codes,
                    bps=bps,
                    **metrics,
                    rolling_low=r.min(),
                    rolling_median=r.median(),
                    rolling_high=r.max(),
                    rolling_hit=(r >= 0.2).mean(),
                )
            )
            for y, v in annual(f).items():
                all_years.append(dict(code=code, bps=bps, year=y, ret=v))
            for d, t, status, val in z.events:
                gaps.append(
                    dict(code=code, bps=bps, date=d, ticker=t, status=status, value=val)
                )
            if code not in codes + ["SPY", "QQQ", "V4E"]:
                continue
            paths.append(
                f[["pre", "post", "close", "ret", "turnover", "fees", "cash", "state"]]
                .reset_index()
                .assign(code=code, bps=bps)
            )
            if bps == 25:
                for d, v in r.items():
                    rolling_rows.append(dict(code=code, end=d, cagr=v))
                for t, pnl in sorted(z.contrib.items(), key=lambda w: -w[1]):
                    holdings.append(
                        dict(code=code, asset=t, gross_pnl_per_initial_dollar=pnl)
                    )
                for o in z.trades:
                    trade_record.append(
                        dict(
                            code=code,
                            signal=o["signal"],
                            date=o["open"],
                            state=o["state"],
                            nav=o["nav"],
                            turnover=o["turnover"] / o["nav"],
                            fees=o["fee"] / o["nav"],
                            cash=o["cash"] / o["nav"],
                            target=json.dumps(o["target"], sort_keys=True),
                            assets=json.dumps(
                                {k: v / o["nav"] for k, v in o["post"].items()},
                                sort_keys=True,
                            ),
                            missing=",".join(o["missing"]),
                        )
                    )
    save(all_stats, "grid")
    save(all_years, "annual")
    save(holdings, "attribution")
    save(gaps, "execution_audit")
    save(rolling_rows, "rolling")
    save(trade_record, "trades")
    pd.concat(paths, ignore_index=True).to_csv(
        sealed / "paths.csv.gz",
        compression={"method": "gzip", "mtime": 0},
        index=False,
        float_format="%.12g",
    )
    grid = pd.DataFrame(all_stats)
    print(
        grid[grid.code.isin(codes + ["SPY", "QQQ", "V4E"])][
            ["code", "bps", "cagr", "drawdown", "turnover", "rolling_hit"]
        ]
        .round(5)
        .to_string(index=False),
        flush=True,
    )
    print(
        "missing",
        sorted({x["ticker"] for x in gaps if x["status"] == "writeoff"}),
        flush=True,
    )
    train = pd.read_csv(OUT / "training" / "grid.csv")
    wf = pd.read_csv(OUT / "training" / "walk.csv")
    gates = []
    scenarios = []
    for code in codes:
        normal = held[code, 10].frame
        stress = held[code, 25].frame
        walk = float(wf[(wf.group == code[0]) & (wf.cost == 25)].total.iloc[0])
        dev = float(
            train[
                (train.code == code) & (train.cost == 25) & (train.cutoff == 2019)
            ].total.iloc[0]
        )
        gates.append(
            gate(
                code,
                normal,
                stress,
                held["SPY", 10].frame,
                held["SPY", 25].frame,
                walk,
                dev,
            )
        )
        print(code, "pass", gates[-1]["passes"], gates[-1]["failed"], flush=True)
        biggest = max(held[code, 25].contrib, key=held[code, 25].contrib.get)
        scheduled = {o["signal"]: o["target"] for o in held[code, 25].trades}
        for bps in (10, 25):
            for label, s in [
                (
                    "plus_one_open",
                    run(
                        p, code, 2020, 2026, bps, delay=1, settlements=settlement
                    ).frame,
                ),
                (
                    "drop_top_" + biggest,
                    run(
                        p,
                        code,
                        2020,
                        2026,
                        bps,
                        excluded=biggest,
                        fixed=scheduled,
                        settlements=settlement,
                    ).frame,
                ),
                (
                    "continuous_oos",
                    run(
                        p, code, START[code[0]], 2026, bps, settlements=settlement
                    ).frame.loc["2020-01-01":],
                ),
                (
                    "full_including_fit",
                    run(
                        p, code, START[code[0]], 2026, bps, settlements=settlement
                    ).frame,
                ),
                *[("neighbour_" + k, held[k, bps].frame) for k in neighbours(code)],
            ]:
                scenarios.append(dict(code=code, bps=bps, variant=label, **stats(s)))
    save(gates, "gates")
    save(scenarios, "sensitivity")
    for cost in (25, 10):
        ret = pd.DataFrame(
            {k: v.frame.ret for (k, bps), v in held.items() if bps == cost}
        )
        assert ret.notna().all(axis=None)
        save(sample(ret), "bootstrap_" + str(cost))
    checks(p, codes + ["SPY", "QQQ", "V4E"], 2020, 2026).to_csv(
        sealed / "replay.csv", index=False
    )
    print("verified")


if __name__ == "__main__":
    evaluate()
