"""Independent verification of the exported monthly panel (Python plus NumPy).

Run with an optional path to the research directory. Does not import any primary
engine modules. This checks outputs conditional on the exported inputs, not
the source databases. Use ordinary Python with assertions enabled.
"""

import csv
import gzip
import math
import sys
from collections import defaultdict
from datetime import date
from pathlib import Path
from statistics import fmean, median

import numpy as np

F = ("accel", "flow", "revision", "sector")
DAY = date.fromisoformat


def sheet(root, name, key, folder="results"):
    with (root / folder / (name + ".csv")).open() as file:
        data = list(csv.DictReader(file))
    result = {tuple(row[i] for i in key.split()): row for row in data}
    assert len(data) == len(result), name
    return result


def verify(record, **calculated):
    for k, v in calculated.items():
        if isinstance(v, (float, int, np.number)) and not isinstance(v, bool):
            assert math.isclose(float(record[k]), v, rel_tol=2e-10, abs_tol=2e-11), (
                k,
                v,
                record,
            )
        else:
            assert record[k] == str(v), (k, v, record)


def test_row(z):
    formation = DAY(z["signal"])
    start = DAY(z["entry"])
    stop = DAY(z["exit"])
    assert formation < start < stop
    assert formation.strftime("%Y-%m") < z["month"] == start.strftime("%Y-%m")
    assert float(z["adv"]) >= 1e6
    assert z["signal"] >= z["member_since"]
    if z["flow"]:
        assert (DAY(z["available_on"]) - DAY(z["period_end"])).days == 61
        assert DAY(z["available_on"]) <= formation
        assert z["period_end"] >= z["member_since"]
        assert float(z["prior_holders"]) >= 20
        verify(z, flow=float(z["holders"]) / float(z["prior_holders"]) - 1)
    if z["accel"]:
        assert 1 <= (formation - DAY(z["filed"])).days <= 125
        assert 1 <= (formation - DAY(z["end"])).days <= 180
        assert z["method"] != "MISSING_NI"
    if z["revision"]:
        assert (
            z["earlier"] <= z["old_posted"] < z["observed"] <= z["posted"] < z["signal"]
        )
        assert 1 <= (formation - DAY(z["observed"])).days <= 10
        assert 25 <= (DAY(z["observed"]) - DAY(z["earlier"])).days <= 35
        assert min(float(z["cnt"]), float(z["old_cnt"])) >= 5


def group_returns(name, strong, weak, common):
    def gross(pool, costs=0):
        fee = costs / 10000
        return fmean(
            0.0
            if z["no_entry"] == "True"
            else (float(z["ret"]) * (1 - fee) - 2 * fee) / (1 + fee)
            for z in pool
        )

    extreme = strong + weak
    industries = (
        sorted({z["industry"] for z in extreme})[1:] if name != "sector" else []
    )
    matrix = np.array(
        [
            [
                1.0,
                float(k < len(strong)),
                float(z["mom"]),
                float(z["volatility"]),
                math.log(float(z["adv"])),
                *[z["industry"] == s for s in industries],
            ]
            for k, z in enumerate(extreme)
        ]
    )
    # Direct full regression with raw controls, solved with pseudoinverse.
    coef = np.linalg.pinv(matrix) @ np.array([float(z["ret"]) for z in extreme])

    def no_exit(rows):
        return sum(r["no_exit"] == "True" for r in rows)

    return {
        "n": len(common),
        "n_high": len(strong),
        "n_low": len(weak),
        "high": gross(strong),
        "low": gross(weak),
        "spread": gross(strong) - gross(weak),
        "controlled": coef[1],
        "top_net": gross(strong, 10),
        "stress": gross(strong, 25),
        "base_net": gross(common, 10),
        "spy": float(common[0]["spy"]),
        "no_entry": sum(z["no_entry"] == "True" for z in common),
        "high_no_entry": sum(z["no_entry"] == "True" for z in strong),
        "no_exit": no_exit(common),
        "high_no_exit": no_exit(strong),
        "low_no_exit": no_exit(weak),
        "base_gross": gross(common),
        "median_spread": median(float(z["ret"]) for z in strong)
        - median(float(z["ret"]) for z in weak),
        "censored": gross([z for z in strong if z["no_exit"] == "False"])
        - gross([z for z in weak if z["no_exit"] == "False"]),
    }


def subperiod(m):
    return (
        "early"
        if int(m[:4]) <= 2018
        else ("repeat" if int(m[:4]) <= 2022 else "holdout")
    )


def stats(rows, index, yearly):
    active = sorted(rows)
    first, last = active[0], active[-1]
    calendar = [k for k in sorted(index) if first <= k <= last]

    def geom(x):
        return math.expm1(
            math.fsum(math.log1p(i) for i in x) * (1 if yearly else 12 / len(calendar))
        )

    def col(s):
        return [rows[t][s] for t in active]

    wealth = peak = 1.0
    draw = 0.0
    for r in col("top_net"):
        wealth *= 1 + r
        peak = max(peak, wealth)
        draw = min(draw, wealth / peak - 1)
    return {
        "n": len(active),
        "span": len(calendar),
        "first": first,
        "last": last,
        "spread": fmean(col("spread")),
        "controlled": fmean(col("controlled")),
        "win_months": fmean(x > 0 for x in col("spread")),
        "top_net": geom(col("top_net")),
        "stress": geom(col("stress")),
        "base_net": geom(col("base_net")),
        "spy_cagr": geom([index[t] for t in calendar]),
        "mdd": draw,
        "gross": geom(col("high")),
        "censored": fmean(col("censored")),
        "median_spread": fmean(col("median_spread")),
        "active": fmean(col("n_high")),
        "high_no_exit": sum(col("high_no_exit")),
        "low_no_exit": sum(col("low_no_exit")),
    }


def bootstrap(series):
    # Compute every 6-month block sum first and then index those with random
    # starts. Truncate just the last draw if n is not divisible by 6.
    n = len(series)
    full, tail = divmod(n, 6)
    draws = np.random.Generator(np.random.PCG64(20261214)).integers(
        0, n, size=(5000, math.ceil(n / 6))
    )
    circular = np.concatenate((series, series[:5]))
    sums = np.convolve(circular, np.ones(6), mode="valid")
    means = sums[draws[:, :full]].sum(axis=1)
    if tail:
        short = np.convolve(circular, np.ones(tail), mode="valid")
        means += short[draws[:, -1]]
    means /= n
    low, high = np.percentile(means, (2.5, 97.5))
    return low, high, (1 + np.count_nonzero(means >= 2 * fmean(series))) / 5001


def verify_summary(summary, series, index):
    pending = {}
    for name, v in series.items():
        spread = [r["spread"] for r in v.values()]
        lo, hi, boot_p = bootstrap(spread)
        yrs = {m[:4] for m in v}
        avgs = {
            year: fmean(r["spread"] for m, r in v.items() if m.startswith(year))
            for year in yrs
        }
        best = max(avgs, key=avgs.get)
        positive = sum(x > 0 for x in avgs.values())
        retained = fmean(r["spread"] for m, r in v.items() if not m.startswith(best))
        p = 1.0 if name == "revision" else boot_p
        control = fmean(r["controlled"] for r in v.values())
        bystage = {
            s: {m: r for m, r in v.items() if subperiod(m) == s}
            for s in ("early", "repeat", "holdout")
        }
        stable = all(
            len(q) >= 30 and sum(r["spread"] for r in q.values()) > 0
            for q in bystage.values()
        )
        hold = stats(bystage["holdout"], index, False)
        complete = hold["n"] == 43
        beats = hold["top_net"] > max(hold["base_net"], hold["spy_cagr"])
        gate = (
            complete
            and stable
            and beats
            and positive >= math.ceil(len(yrs) * 2 / 3)
            and retained > 0
            and control > 0
        )
        pending[name] = p, gate
        verify(
            summary[name,],
            n=len(v),
            spread=fmean(spread),
            lo=lo,
            hi=hi,
            diagnostic_p=boot_p,
            p=p,
            positive_years=positive,
            years=len(yrs),
            best_year=best,
            ex_best=retained,
            controlled=control,
            pass_target=complete and min(hold["top_net"], hold["stress"]) >= 0.2,
        )
    corrected = 0
    for rank, (name, (p, gate)) in enumerate(
        sorted(pending.items(), key=lambda pair: pair[1][0])
    ):
        corrected = min(1, max(corrected, (len(pending) - rank) * p))
        verify(
            summary[name,], holm=corrected, pass_gate=bool(gate and corrected < 0.05)
        )
    print("confirmed all four bootstrap, Holm and target decisions")


def verify_coverage(months, coverage):
    for key, record in coverage.items():
        group = months[key[0]]
        verify(
            record,
            roster=group[0]["roster"],
            former=group[0]["former"],
            former_eligible=sum(z["ex_member"] == "True" for z in group),
            eligible=len(group),
            no_entry=sum(z["no_entry"] == "True" for z in group),
            no_exit=sum(z["no_exit"] == "True" for z in group),
            **{f: sum(bool(z[f]) for z in group) for f in F},
        )
    assert len(coverage) == len(months) - 1


def main(root):
    assert __debug__, "Run without -O"
    months = defaultdict(list)
    index = {}
    with gzip.open(root / "final.csv.gz", "rt") as fh:
        for z in csv.DictReader(fh):
            test_row(z)
            m = z["month"]
            months[m].append(z)
            assert index.setdefault(m, float(z["spy"])) == float(z["spy"])
    assert len(months) == 140
    monthly = sheet(root, "monthly", "factor month")
    segments = sheet(root, "segments", "factor segment")
    annual = sheet(root, "annual", "factor year")
    events = sheet(root, "events", "factor segment horizon")
    summary = sheet(root, "summary", "factor")
    series = defaultdict(dict)
    windows = defaultdict(lambda: defaultdict(list))
    count = 0
    for name in F:
        eligible = set()
        last = {}
        for m, block in sorted(months.items()):
            assert (
                len({r["ticker"] for r in block})
                == len({r["issuer"] for r in block})
                == len(block)
            )
            common = sorted(
                [r for r in block if r[name]],
                key=lambda r: (float(r[name]), r["ticker"]),
            )
            if len(common) < 50:
                eligible.clear()
                continue
            if name == "sector":
                strong = [r for r in common if float(r[name]) in (10, 11)]
                weak = [r for r in common if float(r[name]) in (1, 2)]
            else:
                take = len(common) // 5
                strong, weak = common[-take:], common[:take]
            if m >= "2015-01":
                calc = group_returns(name, strong, weak, common)
                verify(monthly[name, m], **calc)
                series[name][m] = calc
                count += 1
                for z in strong:
                    t = z["ticker"]
                    session = int(z["session"])
                    if t not in eligible or session < last.get(t, -63) + 63:
                        continue
                    last[t] = session
                    for h in ("5", "21", "63"):
                        if z["event" + h]:
                            for stage in ("full", subperiod(m)):
                                windows[name, stage, h][m].append(float(z["event" + h]))
            eligible = {z["ticker"] for z in common} - {z["ticker"] for z in strong}
    assert count == len(monthly)
    print("panel rows", sum(map(len, months.values())), "monthly records", count)
    assert set(windows) == set(events)
    for key, groups in windows.items():
        pooled = [v for g in groups.values() for v in g]
        means = list(map(fmean, groups.values()))
        verify(
            events[key],
            months=len(means),
            n=len(pooled),
            excess=fmean(means),
            win=fmean(v > 0 for v in means),
            win_stock=fmean(v > 0 for v in pooled),
        )
    for (name, section), report in {**segments, **annual}.items():
        rows = {
            m: v
            for m, v in series[name].items()
            if section in (m[:4], "full", subperiod(m))
        }
        calc = stats(rows, index, section.isdigit())
        verify(report, **calc)
        if section == "holdout":
            print(
                name,
                section,
                calc["n"],
                calc["span"],
                "top_net",
                calc["top_net"],
                "stress",
                calc["stress"],
                "spread",
                calc["spread"],
                "adjusted",
                calc["controlled"],
            )
    verify_summary(summary, series, index)
    verify_coverage(months, sheet(root, "coverage", "month"))
    if (root / "initial" / "monthly.csv").exists():
        first = sheet(root, "monthly", "factor month", "initial")
        assert {k: r for k, r in monthly.items() if k[1] < "2023-01"} == first
        print("unchanged pre-holdout monthly records", len(first))
    print(
        "validated",
        len(annual),
        "annual",
        len(segments),
        "segments",
        len(events),
        "event records",
    )


if __name__ == "__main__":
    main(Path(sys.argv[1]) if sys.argv[1:] else Path.cwd())
