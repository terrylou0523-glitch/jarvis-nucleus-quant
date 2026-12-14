"""Rank previously public large and small US holdings by last reported shares x month-end close."""

import gzip
import json
from datetime import date, timedelta

import duckdb
import numpy as np
import pandas as pd
from companies15 import V6
from events13 import foundation
from months15 import D
from segmented15 import class_facts, merge, scale_review
from transfer15 import extend_ndx


def month_data(days):
    q = duckdb.connect(config={"threads": 2, "memory_limit": "480MB"})
    date_list = pd.DataFrame(dict(dt=pd.to_datetime(days)))
    q.register("months", date_list)
    raw = q.sql(
        f"""select p.date::varchar as day, replace(p.ticker,'.','-') as ticker, p.close as price from '{V6}/in/prices_raw.parquet' p semi join months m on p.date=m.dt where p.volume>0 and p.close>0"""
    ).df()
    add = []
    for d in days:
        if d <= "2026-01-28" and d != "2023-06-30":
            continue
        current = []
        for f in sorted((D / "monthly").glob(d + "-*.json.gz")):
            current.extend(json.loads(gzip.decompress(f.read_bytes()))["rows"])
        if not current or len(current) % 900 == 0:
            continue
        for q in current:
            if q["close"] and float(q["close"]) > 0 and int(q["volume"] or 0) > 0:
                add.append((d, q["act_symbol"].replace(".", "-"), float(q["close"])))
    raw = pd.concat(
        [raw, pd.DataFrame(add, columns=["day", "ticker", "price"])], ignore_index=True
    )
    return {
        d: dict(zip(g.ticker, g.price))
        for d, g in raw.drop_duplicates(["day", "ticker"], keep=False).groupby("day")
    }


def adjustments():
    return pd.read_csv(D / "actions.csv")


def links():
    names = pd.read_csv(
        D / "universe.csv.gz", keep_default_na=False, dtype={"code": str}
    )
    filings = pd.read_csv(D / "shares.csv.gz", keep_default_na=False)
    filings["prefer"] = filings.tag.map(
        {
            "EntityCommonStockSharesOutstanding": 1,
            "CommonStockSharesOutstanding": 2,
            "NumberOfSharesOutstanding": 3,
        }
    )
    filings = filings.drop_duplicates(
        ["cik", "end", "filed", "prefer", "shares"]
    ).sort_values(
        ["end", "prefer", "filed", "accession"], ascending=[False, True, True, True]
    )
    filings = filings.drop_duplicates(["cik", "end", "filed", "prefer"], keep=False)
    return names, filings, adjustments()


def prepare():
    p = foundation("vanguard")
    extend_ndx(p)
    days = [p.days[h - 1] for h in p.month_first if p.years[h] >= 2022] + ["2026-12-11"]
    assert len(days) == 61
    price = month_data(days)
    names, f, s = links()
    facts = class_facts()
    f = f[(f.filed >= "2021-06-01") & (f.end >= "2021-06-01")].copy()
    parts = []
    for d in days:
        pub = names.loc[names.public < d, "public"].max()
        members = names[names.public.eq(pub)].copy()
        low = (date.fromisoformat(d) - timedelta(days=185)).isoformat()
        panel = merge(members, f, facts, low, d)
        assert len(panel) == len(members)
        panel["day"] = d
        if d not in price:
            continue
        quote = price[d]
        h = p.days.index(d)
        panel["quote1"] = panel.asset.map(
            lambda t: (
                float(p.raw[h, p.bylabel[t]])
                if t in p.bylabel and p.stock[h, p.bylabel[t]]
                else np.nan
            )
        )
        panel["quote2"] = panel.ticker.map(quote)
        panel["price"] = panel.quote1.fillna(panel.quote2)
        # A missing verified close after the end of the company cannot be repaired from a recycled ticker.
        panel.loc[panel.asset.isin(p.bylabel) & panel.quote1.isna(), "price"] = np.nan
        panel["factor"] = 1.0
        events = s[(s.ex_date > low) & (s.ex_date <= d)]
        changes = {}
        for v in events.itertuples():
            changes.setdefault(v.act_symbol, []).append((v.ex_date, v.split))
        vec = np.ones(len(panel))
        for i, row in enumerate(panel.itertuples()):
            if pd.isna(row.end):
                continue
            for nm in {row.asset, row.ticker}:
                for ex, factor in changes.get(nm, ()):
                    if row.end < ex:
                        vec[i] *= factor
        panel["factor"] = vec
        panel["cap"] = panel.factor * panel.shares * panel.price
        # No substitute for an unidentifiable security. Reject obviously malformed share denominations.
        panel.loc[
            panel.ticker.eq("")
            | panel.asset.duplicated(keep=False)
            | panel.shares.lt(1000)
            | panel.shares.gt(1e11)
            | scale_review(panel),
            "cap",
        ] = np.nan
        panel = panel.sort_values(["cap", "asset"], ascending=[False, True])
        panel["cap_n"] = np.where(panel.cap.gt(0), np.arange(1, len(panel) + 1), np.nan)
        chosen = panel[panel.cap_n <= 500]
        assert (
            chosen.asset.nunique() == len(chosen) == 500
            and (chosen.filed < d).all()
            and (chosen.public < d).all()
        )
        parts.append(panel)
    data = pd.concat(parts, ignore_index=True)
    data.to_csv(
        D / "capital.csv.gz",
        index=False,
        compression={"method": "gzip", "mtime": 0, "compresslevel": 3},
    )
    top = data[data.cap_n <= 500]
    print(
        "months",
        data.day.nunique(),
        "scanned",
        len(data),
        "caps",
        data.cap.count(),
        "latest",
        data.day.max(),
        "unique",
        top.asset.nunique(),
    )
    print("missing histories", sorted(set(top.asset) - set(p.bylabel)))
    print(
        top[top.n > 1050]
        .drop_duplicates("code")[["day", "asset", "name", "shares", "n", "cap_n"]]
        .head(22)
        .to_string(index=False)
    )
    print(
        "missing in top prior 100:",
        data[(data.n <= 100) & data.cap.isna()].groupby("asset").day.count().to_dict(),
    )


if __name__ == "__main__":
    prepare()
