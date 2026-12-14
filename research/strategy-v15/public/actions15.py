"""Check split units on the ex-day close to avoid double counting announcement dates."""

import json
import math

import duckdb
import pandas as pd
from companies15 import V6
from months15 import V10, D
from prep10 import read


def acceptable(raw_before, raw_after, ratio):
    return all(
        math.isfinite(v) and v > 0 for v in [raw_before, raw_after, ratio]
    ) and abs(math.log(raw_before / raw_after / ratio)) < min(
        0.27, abs(math.log(ratio)) * 0.55
    )


def build():
    x = pd.read_csv(V6 / "in/split.csv")
    add = pd.DataFrame(
        [
            v
            for f in sorted(D.glob("split26-*.json"))
            for v in json.loads(f.read_bytes())["rows"]
        ]
    )
    x = pd.concat(
        [x[(x.ex_date >= "2021-05-01") & (x.ex_date < "2026-01-01")], add],
        ignore_index=True,
    )
    x["split"] = x.to_factor.astype(float) / x.for_factor.astype(float)
    x.act_symbol = x.act_symbol.str.replace(".", "-", regex=False)
    x = x[x.split.gt(0) & x.split.ne(1)]
    universe = pd.read_csv(D / "universe.csv.gz", keep_default_na=False)
    syms = set(universe.ticker) | set(universe.asset)
    files = {
        f.stem[:-4]: f
        for root in (D / "quotes", V10 / "in/quotes", V6 / "in/ya")
        for f in root.glob("*.csv.gz")
        if f.stem[:-4] in syms
    }
    events = []
    starts = {}
    for t, file in sorted(files.items()):
        q = read(file)
        starts[t] = q.index.min()
        for d, r in q[
            q.split.gt(0) & q.index.to_series().between("2021-05-01", "2026-12-11")
        ].split.items():
            if r != 1.0:
                events.append((t, d, r, "Yahoo"))
    todo = x[
        x.act_symbol.isin(syms)
        & x.ex_date.lt(x.act_symbol.map(starts).fillna("2100-01-01"))
    ].copy()
    q = duckdb.connect(config={"memory_limit": "580MB", "threads": 2})
    names = pd.DataFrame(
        dict(ticker=[t.replace("-", ".") for t in set(todo.act_symbol)])
    )
    q.register("symbols", names)
    raw = q.sql(
        f"""select p.ticker as sym, p.date::varchar as d, lag(close)over(partition by ticker order by date) as old,close as price from '{V6}/in/prices_raw.parquet' p semi join symbols using(ticker) where date>='2021-04-01' and close>0 and volume>0"""
    ).df()
    lookup = {
        (v.sym.replace(".", "-"), v.d): (v.old, v.price) for v in raw.itertuples()
    }
    rejected = []
    for v in todo.itertuples():
        pair = lookup.get((v.act_symbol, v.ex_date))
        if pair is not None and acceptable(*pair, v.split):
            events.append((v.act_symbol, v.ex_date, v.split, "Dolt"))
        else:
            rejected.append(
                (
                    v.act_symbol,
                    v.ex_date,
                    v.split,
                    "no_day" if not pair else "no_matching_gap",
                )
            )
    z = pd.DataFrame(
        events, columns=["act_symbol", "ex_date", "split", "source"]
    ).sort_values(["act_symbol", "ex_date"])
    assert not z.duplicated(["act_symbol", "ex_date"]).any()
    z.to_csv(D / "actions.csv", index=False)
    pd.DataFrame(rejected, columns=["asset", "day", "factor", "reason"]).to_csv(
        D / "unconfirmed.csv", index=False
    )
    print(
        "events",
        len(z),
        z.source.value_counts().to_dict(),
        "not verified",
        len(rejected),
    )
    print(
        z[
            z.act_symbol.isin(["DXCM", "AMZN", "NVDA", "METCB", "GOOG", "KLAC"])
        ].to_string(index=False)
    )


if __name__ == "__main__":
    build()
