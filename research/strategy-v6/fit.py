"""Expanding-window selection with a fixed one-coordinate neighbour penalty. Development data only."""

import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd
from config import DATA, MODELS, OUT, START, TRAIN_END, neighbours
from execution import annual, records, run, stats
from panel import Prices


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def select(metrics):
    score = {k: s["cagr"] - 0.25 * s["drawdown"] for k, s in metrics.items()}
    robust = {
        k: 0.5 * score[k] + 0.5 * np.mean([score[h] for h in neighbours(k)])
        for k in metrics
    }
    choices = {
        g: min([k for k in metrics if k[0] == g], key=lambda k: (-robust[k], k))
        for g in START
    }
    return choices, score, robust


def fit():
    folder = OUT / "training"
    folder.mkdir(exist_ok=True)
    p = Prices(TRAIN_END).prepare()
    p.evidence(folder)
    choices = {}
    rows = []
    annuals = []
    events = []

    def log(out, n, phase, bps):
        for day, t, status, x in out.events:
            events.append([phase, n, bps, day, t, status, x])

    def trial(n, g, y, bps):
        out = run(p, n, START[g], y, bps, settlements=files[y])
        if y == 2019:
            log(out, n, "train", bps)
        return stats(out.frame)

    files = {y: records(y) for y in range(2016, 2020)}
    for y in range(2016, 2020):
        metrics = {n: trial(n, g, y, 25) for n, (g, *rest) in MODELS.items()}
        choices[y + 1], base, robust = select(metrics)
        for n, s in metrics.items():
            rows.append(
                dict(
                    cutoff=y,
                    code=n,
                    selected=n in choices[y + 1].values(),
                    raw=base[n],
                    score=robust[n],
                    cost=25,
                    **s,
                )
            )
        print(y, choices[y + 1], flush=True)
    for n, (g, *_) in MODELS.items():
        rows.append(
            dict(
                cutoff=2019,
                code=n,
                selected=n in choices[2020].values(),
                cost=10,
                **trial(n, g, 2019, 10),
            )
        )
    wf = []
    for g in START:
        rules = {y: choices[y][g] for y in (2017, 2018, 2019)}
        for bps in (10, 25):
            walk = run(p, rules, 2017, 2019, bps, settlements=files[2019])
            log(walk, g, "walk", bps)
            wf.append(dict(group=g, cost=bps, **stats(walk.frame)))
            for y, value in annual(walk.frame).items():
                annuals.append(
                    dict(group=g, year=y, code=rules[y], cost=bps, ret=value)
                )
    for benchmark in ["SPY", "QQQ", "V4E"]:
        for bps in (10, 25):
            bench = run(p, benchmark, 2017, 2019, bps, settlements={})
            wf.append(dict(group=benchmark, cost=bps, **stats(bench.frame)))
            for y, value in annual(bench.frame).items():
                annuals.append(
                    dict(group=benchmark, year=y, code=benchmark, cost=bps, ret=value)
                )

    def save(data, name):
        pd.DataFrame(data).to_csv(
            folder / (name + ".csv"), index=False, float_format="%.11g"
        )

    save(rows, "grid")
    save(wf, "walk")
    save(annuals, "walk_annual")
    gap = pd.DataFrame(
        events, columns="phase model bps date ticker status info".split()
    )
    gap.to_csv(folder / "execution_audit.csv", index=False, float_format="%.9g")
    print(
        "gaps\n",
        gap.groupby(["status"]).size().to_dict(),
        sorted(set(gap.loc[gap.status == "writeoff", "ticker"])),
    )
    train = pd.DataFrame(rows)
    train = train[(train.cutoff == 2019) & train.selected]
    print(
        "train\n",
        train[["code", "cost", "cagr", "drawdown", "score"]]
        .round(4)
        .to_string(index=False),
    )
    print(
        "walk\n",
        pd.DataFrame(wf)[["group", "cost", "cagr", "drawdown"]]
        .round(4)
        .to_string(index=False),
    )
    lock = {
        "cutoff": TRAIN_END,
        "choices": choices,
        "files": {q.name: sha(q) for q in sorted(folder.glob("*.csv"))},
        "archive_sha256": sha(DATA / "prices.npz"),
    }
    (folder / "lock.json").write_text(json.dumps(lock, sort_keys=True, indent=2) + "\n")


if __name__ == "__main__":
    fit()
