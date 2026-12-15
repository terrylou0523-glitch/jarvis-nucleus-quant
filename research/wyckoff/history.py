"""Export aggregate research for the read-only UI. No security prices or IDs."""

import csv
import json
from argparse import ArgumentParser
from pathlib import Path


def aggregate(root):
    def rows(name, **filters):
        with (root / f"{name}.csv").open(encoding="utf-8") as f:
            return [
                row
                for row in csv.DictReader(f)
                if all(row[k] == v for k, v in filters.items())
            ]

    def pct(x):
        return round(100 * float(x), 2) if x else None

    def compare(x):
        return {
            k: int(x[k]) if k == "paired" else pct(x[k])
            for k in ("paired", "pair", "ci_lo", "ci_hi")
        }

    def base(e):
        return {
            "n": int(e["returns"]),
            "seen": int(e.get("signals", e.get("observations"))),
            "positive": pct(e["win"]),
            "support": pct(e["held"]),
        }

    # Secondary descriptions follow the same anchored low, even if it is
    # displaced by a newer candidate. Keep the initial event denominator.
    follow = {}
    for row in rows("transitions", source="main"):
        if row["event"] == "SC" and row["target"] != "AR":
            continue
        follow[row["event"]] = {
            "target": row["target"],
            "n": int(row["complete"]),
            "hit": int(row["reached"]),
            "days": float(row["median_days"]),
            "failed": int(row["lost"]) + int(row["false_break"]),
            "still_held": int(row["failed_but_held"]),
        }

    support = rows("support")[0]
    study = rows("primary", period="all", source="main", fee="10")[0]
    assert int(study["returns"]) == int(support["settled"])
    return {
        "version": "wyckoff-1",
        "date": "2026-12-14",
        "follow": follow,
        "stocks": {
            e["event"]: base(e) for e in rows("events", source="main", horizon="20")
        },
        "market": {
            sym: {
                e["event"]: base(e)
                for e in rows("etfs", symbol=sym)
                if e["event"] in {"SC", "ST", "SOS"}
            }
            for sym in ("SPY", "QQQ", "IWM")
        },
        "sos": compare(study),
        "conditional": {
            e["trend"]: compare(e) for e in rows("by_market", source="main")
        },
        "extension": compare(rows("extension")[0]),
        "held": int(support["support_held"]),
        "loss": int(support["support_held_but_loss"]),
        "distance": pct(support["median_open_to_support"]),
    }


if __name__ == "__main__":
    p = ArgumentParser()
    p.add_argument("out", type=Path)
    p.add_argument("file", type=Path)
    a = p.parse_args()
    a.file.write_text(
        json.dumps(aggregate(a.out), ensure_ascii=False, indent=2, allow_nan=False)
        + "\n",
        encoding="utf-8",
    )
