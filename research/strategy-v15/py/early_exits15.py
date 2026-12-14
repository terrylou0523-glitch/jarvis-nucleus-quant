"""Check the final rows and an external lifetime-return inventory. Diagnostics only.

The ASU workbook was published later. No field here enters the account,
ranking, exit date, imputed recovery or a prospective quote.
"""

import os

import duckdb
import pandas as pd
from early15 import OUT, V8
from evaluate import tag


def compare():
    payments = pd.read_csv(OUT / "assumptions.csv").query("period=='linked'").copy()
    ids = {tag(t): t for t in range(1, 200000)}
    payments["id"] = payments.asset.map(ids)
    assert payments.id.notna().all() and payments.asset.is_unique
    tape = os.environ["TAPE"]
    others = os.environ["OTHER_TYPES"]
    asu = V8 / "investigation/asu0.csv"
    with duckdb.connect(config={"threads": "2", "memory_limit": "400MB"}) as db:
        db.register("receipt", payments)
        summary = db.sql(f"""
        with history as (
          select t.id,min(d) as first_day,max(d)as final_day,
          max(d)filter(where ret is not null)as last_ret,
          product(1.+ret::double order by d) as gross,
          count(*)filter(where d>c.last_session::date) as tail_rows,
          count(ret)filter(where d>c.last_session::date) as tail_returns,
          count(price)filter(where d>c.last_session::date)as tail_prices
          from read_parquet('{tape}') t join receipt c using(id) group by t.id
        ), classes as (
          select t.id,count(*) filter(where d>c.last_session::date) as later_other
          from read_parquet('{others}') t join receipt c using(id)group by t.id
        ), candidates as (
          select c.asset,c.last_session,h.first_day,h.final_day,h.tail_rows,h.tail_prices,h.tail_returns,
          coalesce(o.later_other,0)as later_other,
          case when h.first_day>'1968-01-02'::date and abs(u.first-h.first_day)<=4 then (1+u.cum)/h.gross end as implied
          from receipt c join history h using(id) left join classes o using(id)
          left join read_csv('{asu}')u on u.last=c.last_session::date or u.last=h.last_ret
        )
        select asset,last_session,first_day,final_day,tail_rows,tail_prices,tail_returns,later_other,
        count(implied) as candidates,case when count(implied)=1 then max(implied)end as implied_if_unique
        from candidates group by all order by last_session,asset
        """).df()
    assert len(summary) == len(payments)
    summary.to_csv(OUT / "exit_checks.csv", index=False, float_format="%.11g")
    print(
        "Inventories",
        len(summary),
        "single date match",
        int(summary.candidates.eq(1).sum()),
    )
    x = summary.implied_if_unique.dropna()
    print(
        "Range",
        x.min(),
        x.max(),
        "within 1%",
        int((x.sub(1).abs() <= 0.01).sum()),
        "median",
        x.median(),
    )


if __name__ == "__main__":
    compare()
