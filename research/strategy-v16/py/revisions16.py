"""Compare the published first pull with a later provider update.
Keep both. Never silently replace a frozen historical result.
"""

import json

import pandas as pd
from app.reversal import observe
from bottom16 import process
from inputs16 import DATA, OUT
from source16 import ABROAD, HOLDOUT, USA, load
from summary16 import pair


def main():
    original = pd.read_csv(OUT / "events.csv.gz")
    additional = pd.read_csv(OUT / "extra_events.csv")
    comparisons = []
    updated = []
    for sym in USA + ABROAD + HOLDOUT + ("HSI",):
        p, meta = load(sym)
        pool = (
            "us"
            if sym in USA
            else "overseas"
            if sym in ABROAD
            else "additional"
            if sym in HOLDOUT
            else "index"
        )
        new = pd.DataFrame(process(sym, pool, p.index.tolist(), p.tolist(), {}))
        old = additional if sym in HOLDOUT else original
        old = old[old.symbol == sym]
        a = pair(old[old.rule == "confirm"], old[old.rule == "dip"])
        b = pair(new[new.rule == "confirm"], new[new.rule == "dip"])
        t = observe(p.to_dict(), p.index.tolist())
        diff = old.merge(new, on=["onset", "rule"], suffixes=["_a", "_b"], how="outer")
        shifted = (diff.day_a.fillna("-") != diff.day_b.fillna("-")).sum()
        comparisons.append(
            dict(
                symbol=sym,
                end=p.index[-1],
                file_sha256=meta["sha256"],
                pool=pool,
                all_rule_changes=shifted,
                n=len(b),
                common_events=len(a.index.intersection(b.index)),
                new_windows=len(b.index.difference(a.index)),
                old_windows=len(a.index.difference(b.index)),
                mean_change=b["return"].mean() - a["return"].mean(),
                holding_rate=b.held.mean(),
                joint=b.joint.mean(),
                mean_return=b["return"].mean(),
                status=t.get("state"),
                signal=t.get("signal"),
                last_low=t.get("low_day"),
                bounce=t.get("bounce"),
                drawdown=t.get("drawdown"),
            )
        )
        # Inspect the raw price and adjustment factors on any changed episode date.
        raw = json.loads((DATA / (sym + ".d1")).read_text())["chart"]["result"][0]
        levels = pd.Series(
            raw["indicators"]["quote"][0]["close"],
            index=pd.to_datetime(raw["timestamp"], unit="s", utc=True)
            .tz_convert(raw["meta"]["exchangeTimezoneName"])
            .strftime("%Y-%m-%d"),
        )
        for _, onset in a.index.symmetric_difference(b.index):
            peak = p.loc[:onset].iloc[-252:].idxmax()
            factors = p.loc[peak:onset] / levels.loc[peak:onset]
            updated.append(
                dict(
                    symbol=sym,
                    onset=onset,
                    peak=peak,
                    adjusted_ratio=p[onset] / p[peak],
                    raw_ratio=levels[onset] / levels[peak],
                    factor_spread=factors.max() / factors.min() - 1,
                )
            )
    pd.DataFrame(comparisons).to_csv(OUT / "vendor_recheck.csv", index=False)
    pd.DataFrame(
        updated,
        columns=[
            "symbol",
            "onset",
            "peak",
            "adjusted_ratio",
            "raw_ratio",
            "factor_spread",
        ],
    ).to_csv(OUT / "vendor_boundaries.csv", index=False)


if __name__ == "__main__":
    main()
