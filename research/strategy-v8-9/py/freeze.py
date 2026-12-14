"""Freeze both research branches before starting either later historical sample."""

import json
from pathlib import Path

from control import INPUT, OUTPUT, mapping, sha, signals_dir, target

from provenance import partitions

SOURCE = Path(__file__).resolve().parent


def files():
    return {p.name: sha(p) for p in sorted(SOURCE.glob("*.py"))}


def months(ver):
    d = target(ver)
    record = json.loads((d / "decisions.json").read_text())
    assert record["cutoff"] == "1994-12-30"
    for k, v in record["csv"].items():
        assert sha(d / k) == v, k
    for year, v in record["monthly"].items():
        assert sha(signals_dir(ver) / f"{year}.json") == v, year
    return list(record["choices"]["1995"].values())


def digest():
    base = [
        "predictors.parquet",
        "GSPC.csv",
        "QQQ.csv",
        "SPY.csv",
        "ff.dat",
        "SignalDoc.csv",
    ]
    train = [
        k
        for v in [8, 9]
        for k in [target(v) / "decisions.json", target(v) / "independent.csv"]
    ]
    return {
        "code": files(),
        "inputs": partitions(),
        "raw": {k: sha(INPUT / k) for k in base},
        "evidence": {str(k): sha(k) for k in train},
        "v8": months(8),
        "v9": months(9),
    }


def check():
    assert digest() == json.loads((OUTPUT / "lock.json").read_text()), (
        "Lock differs from the registered files"
    )


if __name__ == "__main__":
    if (OUTPUT / "lock.json").exists():
        check()
    else:
        mapping(OUTPUT / "lock.json", digest())
