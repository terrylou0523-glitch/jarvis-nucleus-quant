"""Integrity records. Do not ship data files with third-party prices or security-level holdings."""

import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd
from prep10 import DATA, HERE, OLD


def digest(path):
    with Path(path).open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def array_hash(item):
    h = hashlib.sha256()
    h.update(str(item.dtype).encode())
    h.update(str(item.shape).encode())
    h.update(np.ascontiguousarray(item).tobytes())
    return h.hexdigest()


def metadata():
    data = {}
    for line in ["resolved", "limited"]:
        prices = np.load(DATA / (line + ".npz"))
        data[line] = {t: array_hash(prices[t]) for t in prices.files}
    for name in [
        "membership.csv",
        "rosters.csv",
        "matched.csv",
        "VTI.csv.gz",
        "ff.dat",
        "choices.csv",
        "verify10.csv",
    ]:
        data[name] = digest(DATA / name)
    data["v6_prices"] = digest(OLD / "prices.npz")
    data["quotes"] = {
        z.name: digest(z) for z in sorted((DATA / "quotes").glob("*.csv.gz"))
    }
    data["dolt"] = {z.name: digest(z) for z in sorted((DATA / "dolt").glob("*.json"))}
    (HERE / "inputs.json").write_text(json.dumps(data, indent=2, sort_keys=True) + "\n")
    a = pd.read_csv(DATA / "matched.csv")
    a["channel"] = a.key.str[0].map(
        {
            "D": "exchange_archive",
            "Y": "adjusted_split_reversed",
            "E": "exchange_supplement",
            "A": "prior_daily_archive",
            "C": "documented_cash",
        }
    )
    a["error"] = abs(a.gap)
    x = a.groupby(["qd", "dt", "channel"]).agg(
        records=("t", "count"),
        matches=("test", "sum"),
        max_relative_gap=("error", "max"),
    )
    x.to_csv(HERE / "out/quarter_checks.csv", float_format="%.10g")
    assert x.records.sum() == x.matches.sum() == 14500


if __name__ == "__main__":
    metadata()
