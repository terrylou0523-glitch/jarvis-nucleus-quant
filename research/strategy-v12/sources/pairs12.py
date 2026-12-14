"""Obtain all issuer candidates consistent with reported share value rounding at that date."""

import os
from pathlib import Path

import duckdb
import pandas as pd
from sec12 import D

V8 = Path(os.environ.get("V8_HOME", D.parents[1] / "strategy-v8-9"))
COVER = Path(os.environ.get("ISSUER_DIR", V8 / "investigation"))
MONTH = Path(os.environ.get("COMPETITION", "/dev/shm/v8/competition.parquet"))
TAPE = os.getenv("TAPE", "/dev/shm/v7/tape.parquet")
OTHER = os.getenv("OTHER_TYPES", "/dev/shm/v8/others.parquet")


def pairs():
    q = duckdb.connect(config={"threads": "2", "memory_limit": "750MB"})
    a = pd.read_csv(D / "fund.csv")
    a["n"] = a.index
    a = a.rename(columns={"asof": "end_date"})
    q.register("a", a)
    q.sql(
        f"""create temp table cal as select distinct max(d) as d,last_day(d) as month from read_parquet('{TAPE}') where d between '2004-09-01' and '2019-06-30' and month(d)%3=0 group by 2"""
    )
    print("periods", q.sql("from cal").df().shape, flush=True)
    q.sql(f"""create temp table live as
  select z.id,z.d,c.month as dt,cast(strftime(z.d,'%Y%m%d') as int) as dnum, z.sh, z.ex,z.price,z.shares
  from (select id,d,sh,ex,price,shares from read_parquet('{TAPE}') union all select id,d,sh,ex,price,shares from read_parquet('{OTHER}'))z inner join cal c on z.d=c.d where abs(price)>0""")
    print("all", q.sql("from live").df().shape, flush=True)
    q.sql("""create temp table feasible as select n,z.id,z.d,z.dnum,z.sh,z.ex,z.price as close,z.shares,abs(abs(z.price::double)-a.price) as gap,
  z.shares*abs(z.price::double) as cap, a.units/(1000.*z.shares) as fraction
  from a join live z on a.end_date::date=z.dt and abs(abs(z.price::double)-a.price) <= greatest(.015, .0005*a.price, 510./a.units)""")
    print(
        "candidates",
        q.sql("select count(*),count(distinct n)from feasible").fetchall(),
        flush=True,
    )
    q.sql(f"""create temp table links as select distinct g.lpermno as id, g.gvkey, c.cik, g.linkdt,g.linkenddt, c.sec_start_date as start,c.sec_end_date as finish,c.sec_company_name as cn, c.link_company_name as co
  from read_parquet('{COVER}/gvkey_permco_permno.pq')g join read_parquet('{COVER}/cik_gvkey.pq') c on c.gvkey=g.gvkey where g.lpermno in(select id from feasible)
  and coalesce(try_cast(g.linkenddt as int),20991231)>=20040901""")
    q.sql(f"""create temp table names as
  select distinct l.id,l.dnum,any_value(m.ticker) as sym,any_value(m.issuer) as issuer
  from live l inner join read_parquet('{MONTH}')m on m.id=l.id and m.d=l.dnum group by 1,2""")
    paths = q.sql("""select z.*,m.sym,m.issuer,l.gvkey,l.cik,l.cn,l.co, l.start,l.finish
 from feasible z left join names m on m.id=z.id and m.dnum=z.dnum
 left join links l on z.id=l.id and z.dnum between l.linkdt and coalesce(try_cast(l.linkenddt as int),20991231)
 and z.dnum between coalesce(l.start,0)-20000 and coalesce(l.finish,20991231)+20000
 order by z.n,z.gap,z.id""").df()
    print("paths", paths.shape, flush=True)
    q.from_df(paths).write_parquet(str(D / "possible.parquet"))
    if not (D / "market.parquet").is_file():
        data = q.sql(
            "select z.*,m.sym,m.issuer from live z left join names m using(id,dnum)"
        ).df()
        q.from_df(data).write_parquet(str(D / "market.parquet"))


if __name__ == "__main__":
    pairs()
