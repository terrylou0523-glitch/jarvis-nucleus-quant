from pathlib import Path

import duckdb
import numpy as np
import pandas as pd

src = np.load("in/prices10.npz")
names = src["names"].tolist()
d = src["dates"]
a = src["adj"]
z = src["close"]
q = duckdb.connect(config={"threads": 2, "memory_limit": "620MB"})
q.sql(
    """create table tickers as select PERMNO::int as id, date::int as month,TICKER as symbol from 'in/tickers.csv.gz' where date>=20100101 union all select id,d,ticker from 'in/competition.parquet' where d>=20100101"""
)
r = pd.read_csv("in/membership.csv")
v = pd.read_csv("in/matched.csv")
w = (
    v.groupby("asset", as_index=False)
    .agg(start=("dt", "min"), end=("dt", "max"))
    .assign(ticker=lambda x: x.asset)
)
b = pd.concat([r[["asset", "ticker", "start", "end"]], w], ignore_index=True)
b.ticker = b.ticker.replace(
    {"ANRZQ": "ANR", "BTUUQ": "BTU", "BRK-B": "BRK", "BF-B": "BF"}
)
q.register("symbols", b)
q.sql(
    """create table choices as select asset, ticker,id,min(month) mn,max(month) mx,count(*) n from (select distinct asset,ticker,id,month from symbols a join tickers b on a.ticker=b.symbol and b.month between replace(a.start,'-','')::bigint and replace(a.end,'-','')::bigint)group by 1,2,3"""
)
m = q.sql("select * from choices order by asset,id").df()
m.to_csv("in/choices.csv", index=False)
p = Path("in/mapped10.parquet")
if not p.is_file():
    q.sql(
        """copy(select t.id,t.d,price,ret from (select id,d,price,ret from 'in/tape.parquet' union all select id,d,price,ret from 'in/others.parquet') t semi join choices c using(id) where t.d>='2010-01-01' and t.price>0) to 'in/mapped10.parquet' (format parquet,compression zstd)"""
    )
x = q.sql("from 'in/mapped10.parquet'").df()
lookup = {t: g for t, g in x.groupby("id")}
kept = []
day = d.astype("datetime64[D]")
for r in m.itertuples():
    i = names.index(r.asset)
    g = lookup.get(r.id)
    if g is None:
        continue
    g = g.sort_values("d")
    ix = np.searchsorted(day, g.d.values.astype("datetime64[D]"))
    assert np.all(day[ix] == g.d.values.astype("datetime64[D]"))
    good = a[ix, i] > 0
    diff = np.abs(z[ix[good], i] / g.price.to_numpy()[good] - 1)
    ret = a[ix, i] / np.roll(a[ix, i], 1) - 1
    ok = good & np.isfinite(ret) & np.isfinite(g.ret)
    ok.iloc[0] = False
    err = abs(ret[ok] - g.ret[ok])
    valid = len(diff) > 90 and (
        np.median(diff) < 0.002
        or (len(err) > 90 and err.median() < 0.0004 and err.quantile(0.9) < 0.005)
    )
    kept.append(
        {
            "asset": r.asset,
            "ticker": r.ticker,
            "id": r.id,
            "start": d[ix[0]],
            "finish": d[ix[-1]],
            "paired": len(diff),
            "medprice": np.median(diff) if len(diff) else np.nan,
            "daymed": err.median(),
            "day90": err.quantile(0.90),
            "agree": valid,
            "miss": int((~good).sum()),
        }
    )
audit = pd.DataFrame(kept)
audit.to_csv("in/verify10.csv", index=False, float_format="%.8g")
