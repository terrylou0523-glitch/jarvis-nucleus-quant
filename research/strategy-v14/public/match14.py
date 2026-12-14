"""Check terminal dates and names using an independent historical inventory. Never set a trading return from research published later."""

import os

import duckdb
import pandas as pd
from size14 import V8, D


def match():
    q = duckdb.connect(config={"threads": "2", "memory_limit": "780MB"})
    needs = pd.read_csv(D / "cases.csv").drop_duplicates("asset")
    q.register("need", needs)
    q.sql(
        f"""create temp table counts as select id,min(d) as first_d,max(d)as last_d,max(d)filter(where ret is not null)as latest,product(1.+ret::double) as gross from '{os.environ["TAPE"]}' where id in(select id from need)group by id"""
    )
    a = q.sql(f"""select n.id,n.asset,n.name,n.cik,n.last_session,n.price,n.day,c.first_d,c.last_d,u.name as firm,u.first-c.first_d as shift_days,(1+u.cum)/c.gross as implied
 from need n join counts c using(id) left join read_csv('{V8}/investigation/asu0.csv')u on (u.last=n.last_session::date or u.last=c.latest)
 order by n.last_session,abs(shift_days)""").df()
    a.to_csv(D / "external.csv", index=False)
    b = a.drop_duplicates("id").copy()
    b["label"] = b.name.fillna(b.firm)
    b["key"] = ["z%03d" % i for i in range(1, len(b) + 1)]
    b.to_csv(D / "key.csv", index=False)
    v = pd.read_csv(D / "filings.csv")
    m = b[~b.asset.isin(v.asset)]
    print("no filing selected", len(m))
    for r in m.itertuples():
        print(
            r.key,
            r.last_session,
            r.id,
            str(r.label)[:27],
            round(r.price, 3),
            r.shift_days,
            round(r.implied, 4),
        )


if __name__ == "__main__":
    match()
