"""P10 scalar ranking replication and capitalisation membership sensitivity.
The original ranking is loaded only after the independent scoring loop completes.
"""

import hashlib
import json
import os
from contextlib import chdir
from pathlib import Path

import numpy as np
import pandas as pd
from app.p10 import bull_state, rank, rate
from size14 import V8, links
from tape import history, index_trail, raw

BASE = Path(__file__).resolve().parents[1]
OUT = BASE / "out"
D = BASE / "in"
V14 = Path(os.environ.get("V14_HOME", BASE.parent / "strategy-v14")).resolve()
LARGE = "large"
SIZES = {"large": 500, "wider": 550, "narrow": 450, "lag": 500}


def score(r, prices, indices):
    return {
        int(j): rate(
            prices[:, j].astype(float).tolist(), r[:, j].astype(float).tolist()
        )
        for j in sorted(indices)
    }


def lagged_shares(r, p, shares):
    # Adjust only recognisable share splits. Minor dividends do not alter inferred shares.
    first = shares[0].astype(float).copy()
    ok = np.isfinite(first) & (first > 0)
    adjacent = (p[:-1] > 0) & (p[1:] > 0) & np.isfinite(r) & (r > -1)
    update = np.ones(r.shape)
    update[adjacent] = (
        p[:-1][adjacent].astype(float) * (1 + r[adjacent]) / p[1:][adjacent]
    )
    split = (update > 1.20) | (update < 0.80)
    common = np.array(
        [
            1.25,
            4.0 / 3.0,
            1.5,
            5.0 / 3.0,
            2.0,
            2.5,
            3.0,
            4.0,
            5.0,
            6.0,
            7.0,
            8.0,
            10.0,
            12.0,
            15.0,
            20.0,
            25.0,
            30.0,
            50.0,
            100.0,
        ]
    )
    common = np.r_[common, 1.0 / common]
    for h, j in zip(*np.where(split)):
        f = update[h, j]
        closest = common[np.argmin(np.abs(common - f))]
        if abs(closest / f - 1) <= 0.01:
            first[j] *= closest
        else:
            ok[j] = False
    return np.where(ok, first, np.nan)


def rebuild():
    companies = links()
    report = []
    outputs = {k: [] for k in SIZES}
    with chdir(V8):
        init = np.concatenate([raw(y)[0] for y in range(1993, 2025)])
        ix = index_trail("GSPC", init).tolist()
    market = None
    daily = {}
    for h in range(199, len(ix)):
        market = bull_state(ix[h - 199 : h + 1], market)
        daily[str(init[h])] = market
    for year in range(1995, 2025):
        with chdir(V8):
            days, ids, r, p, shares = history(year)
        ends = np.flatnonzero(np.diff(days.astype("datetime64[M]").astype(int)) != 0)
        for a, h in zip(ends, ends[1:]):
            if int(str(days[h + 1])[:4]) != year:
                continue
            when = str(days[h])
            trade = str(days[h + 1])
            now = int(when.replace("-", ""))
            alias = (
                companies[(companies.start <= now) & (companies.finish >= now)]
                .sort_values(["id", "start", "firm"])
                .set_index("id")
                .firm.to_dict()
            )
            now_shares = shares[h]
            before = lagged_shares(r[a + 1 : h + 1], p[a : h + 1], shares[a : h + 1])
            scopes = {}
            for method, units in [("current", now_shares), ("previous", before)]:
                cap = np.abs(p[h].astype(float)) * units
                full = [
                    (float(c), int(ids[j]), j)
                    for j, c in enumerate(cap)
                    if c > 0 and np.isfinite(c)
                ]
                order = [v[2] for v in sorted(full, key=lambda row: (-row[0], row[1]))]
                for key, n in SIZES.items():
                    if (method == "previous") == (key == "lag"):
                        scopes[key] = order[:n]
            chosen = set(scopes["wider"]) | set(scopes["lag"])
            scores = score(r[h - 251 : h + 1], p[h - 19 : h + 1], chosen)
            for key, slots in scopes.items():
                rows = [
                    (int(ids[j]), alias.get(int(ids[j]), -int(ids[j])), scores[j])
                    for j in slots
                    if scores[j] is not None
                ]
                ranked = rank(rows)
                block = dict(
                    signal=when, trade=trade, bull=bool(daily[when]), P=ranked[:40]
                )
                outputs[key].append(block)
                report.append(
                    dict(
                        key=key,
                        signal=when,
                        trade=trade,
                        bull=bool(daily[when]),
                        names=len(slots),
                        eligible=len(rows),
                        companies=len(ranked),
                        known_firms=sum(i in alias for i in ranked),
                        digest=hashlib.sha256(
                            json.dumps(ranked[:40]).encode()
                        ).hexdigest(),
                    )
                )
        if year % 5 == 4:
            print(year, len(outputs["large"]), flush=True)
    for k in SIZES:
        (D / (k + ".json")).write_text(json.dumps(outputs[k]))
    reference = json.loads((V14 / "in/large.json").read_text())
    check = []
    for new, old in zip(outputs[LARGE], reference, strict=True):
        check.append(
            dict(
                signal=new["signal"],
                trade=new["trade"],
                same_dates=all(new[k] == old[k] for k in ("signal", "trade")),
                same_guard=new["bull"] == old["bull"],
                same_rank=new["P"] == old["P"],
                overlap=len(set(new["P"][:10]) & set(old["P"][:10])),
            )
        )
    tests = pd.DataFrame(check)
    print(tests[["same_dates", "same_guard", "same_rank"]].sum(), flush=True)
    tests.to_csv(OUT / "replication.csv", index=False)
    pd.DataFrame(report).to_csv(OUT / "size_coverage.csv", index=False)
    assert (
        len(check) == 360
        and tests[["same_dates", "same_guard", "same_rank"]].all().all()
    )


if __name__ == "__main__":
    rebuild()
