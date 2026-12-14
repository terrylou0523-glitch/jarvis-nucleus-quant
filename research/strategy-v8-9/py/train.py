"""Select using only the data ending in 1994. No post-1994 prices or rankings."""

import pandas as pd
from control import COSTS, mapping, sha, signals_dir, target, universe
from ledger import run
from market import Tape
from scores import dump, metrics, selection, sensitivity, yearly


def fit(version=8):
    styles, models, all_sets = universe(version)
    base = 1970 if version == 8 else 1980
    dest = target(version)
    dest.mkdir(parents=True, exist_ok=True)
    p = Tape(base, 1994, version=version)
    assert p.days[-1].startswith("1994-12") and len(p.signals) == (1995 - base) * 12
    p.indicators(dest)
    decisions = {}
    report = []
    for year in range(1989, 1995):
        rows = []
        for code in models:
            x = run(p, code, 1980, year, cost=25)
            rows.append(
                dict(code=code, cutoff=year, **metrics(p, 1980, year, x.ret, x))
            )
        raw, blend, leaders = selection(pd.DataFrame(rows), version)
        for r in rows:
            c = r["code"]
            r.update(raw=raw[c], score=blend[c], selected=c in leaders.values())
        report.extend(rows)
        decisions[year + 1] = leaders
        print(year, leaders, flush=True)
    dump(report, dest / "choices.csv")
    rows = []
    by_year = []
    for bps in COSTS:
        for g in styles:
            m = {y: decisions[y][g] for y in range(1990, 1995)}
            v = run(p, m, 1990, 1994, bps, detail=True)
            rows.append(dict(style=g, bps=bps, **metrics(p, 1990, 1994, v.ret, v)))
            for y, ret in yearly(p, 1990, 1994, v.ret).items():
                by_year.append(
                    {"style": g, "code": m[y], "bps": bps, "year": y, "ret": ret}
                )
        us = p.baseline("US", 1990, 1994)
        rows.append(dict(style="US", bps=bps, **metrics(p, 1990, 1994, us)))
        for y, ret in yearly(p, 1990, 1994, us).items():
            by_year.append(
                {"style": "US", "code": "US", "bps": bps, "year": y, "ret": ret}
            )
    dump(rows, dest / "walk.csv")
    dump(by_year, dest / "walk_annual.csv")
    print(
        pd.DataFrame(rows)
        .query("bps==25")[["style", "cagr", "drawdown"]]
        .round(3)
        .to_string(index=False),
        flush=True,
    )
    rows = []
    for era, a, b in [
        ("early", 1970, 1979),
        ("fit", 1980, 1989),
        ("development", 1980, 1994),
    ]:
        if a < base:
            continue
        for c in all_sets:
            if era == "early" and c[0] not in "MP":
                continue
            for cost, loss in [(25, 1.0), (10, 1.0), (25, 0.30), (25, 0.0)]:
                rows.append(dict(era=era, **sensitivity(p, c, a, b, cost, loss)))
        for cost in COSTS:
            rows.append(
                dict(
                    era=era,
                    code="US",
                    bps=cost,
                    haircut=1.0,
                    **metrics(p, a, b, p.baseline("US", a, b)),
                )
            )
        print(era, len(rows), flush=True)
    dump(rows, dest / "history.csv")
    manifest = {
        f.name: sha(f)
        for f in sorted(dest.glob("*.csv"))
        if f.name != "independent.csv"
    }
    ranks = {str(y): sha(signals_dir(version) / f"{y}.json") for y in range(base, 1995)}
    mapping(
        dest / "decisions.json",
        {"cutoff": p.days[-1], "choices": decisions, "csv": manifest, "monthly": ranks},
    )
    print("locked", decisions[1995], flush=True)


if __name__ == "__main__":
    import sys

    fit(int(sys.argv[1]))
