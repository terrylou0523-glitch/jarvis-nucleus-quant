"""Date- and security-specific links for Item 2.02 events. No prices or future labels."""

import json
import os
from pathlib import Path

import duckdb
import pandas as pd
from evaluate import tag
from patch10 import issuers

BASE = Path(__file__).resolve().parents[1]
D = BASE / "in"
OUT = BASE / "out"
V8 = Path(os.getenv("V8_HOME", BASE.parent / "strategy-v8-9"))
V10 = Path(os.getenv("V10_HOME", BASE.parent / "strategy-v10"))
V12 = Path(os.getenv("V12_HOME", BASE.parent / "strategy-v12"))
REF = V8 / "investigation"


def basics():
    q = duckdb.connect(config={"memory_limit": "790MB", "threads": 2})
    early = pd.read_csv(V12 / "in/book.csv")
    ids = {tag(i): i for i in range(10000, 200000)}
    transfer = pd.read_csv(V10 / "out/repair.csv")
    transfer["id"] = transfer.security.map(ids)
    assert transfer.id.notna().all()
    sp = issuers(pd.read_csv(V10 / "in/membership.csv"))
    sp = sp[(sp.end > "2011-12-28") & (sp.start <= "2026-12-11")]
    pub = pd.read_csv(V10 / "in/matched.csv")
    allassets = set(sp.asset) | set(pub.asset)
    needed = pd.DataFrame({"id": sorted(set(early.id) | set(transfer.id))})
    q.register("wanted", needed)
    q.sql(f"""create temp table l as select distinct g.lpermno::int as id, g.lpermco::int as company, g.gvkey as gv, g.linkdt as start, coalesce(try_cast(g.linkenddt as int),20991231) as finish
  from read_parquet('{REF}/gvkey_permco_permno.pq') g inner join wanted w on w.id=g.lpermno
  where coalesce(try_cast(g.linkenddt as int),20991231)>=20040901 and g.linktype in ('LC','LU','LS')""")
    q.sql(f"""create temp table links as
 select distinct l.*,c.cik::int as cik,c.source, greatest(l.start,coalesce(try_cast(c.link_start_date as int),19000101))lo,least(l.finish,coalesce(try_cast(c.link_end_date as int),20991231))hi
 from l inner join read_parquet('{REF}/cik_gvkey.pq')c on c.gvkey=l.gv where c.cik>0 and c.link_desc='Valid CIK-GVKEY Link'""")
    q.sql(f"""create temp table events as
 select distinct cik::int as cik,accession,filed::date as filed,report::date as reported,accepted,cast(replace(filed,'-','')as int)as di
 from read_csv('{D}/events.csv.gz',all_varchar=true)
 where filed::date-report::date between 0 and 7""")
    q.sql(
        """create temp table dated as select distinct l.id,l.company,l.gv,l.cik,e.accession,e.filed,e.reported from events e join links l on l.cik=e.cik and e.di between l.lo and l.hi"""
    )
    print(
        "global, eligible, linked",
        q.sql(
            "from (select count(*)from events)cross join(select count(*),count(distinct id)from dated)"
        ).fetchall(),
    )
    print(
        "ambiguous",
        q.sql(
            "select count(*),sum(n)from(select id,year(filed),count(distinct cik)n from dated group by 1,2 having n>1)"
        ).fetchall(),
    )
    data = q.sql("from dated order by id,filed,cik,accession").df()
    links = q.sql(
        "select distinct id,company,gv,start,finish from l order by id,start"
    ).df()
    print("No links", len(set(needed.id) - set(data.id)), "of", len(needed))
    q.from_df(data).write_parquet(str(D / "dates.parquet"))
    links.to_csv(D / "company.csv", index=False)
    transfer.to_csv(D / "references.csv", index=False)
    records = json.loads(
        Path(os.getenv("CURRENT_TICKERS", "/tmp/review-sec.json")).read_bytes()
    )["data"]
    lookup = {r[2].replace(".", "-"): (r[0], r[1]) for r in records}
    alias = []
    for asset in sorted(allassets):
        names = pub[pub.asset.eq(asset)].name.drop_duplicates()
        k = lookup.get(asset)
        code = k[0] if k else 0
        active = transfer[transfer.asset.eq(asset)]
        previous = active.id.iloc[-1] if len(active) else None
        v = data[(data.id == previous) & (data.filed >= "2023-01-01")]
        test = bool((v.cik == code).any()) if code else False
        alias.append(
            dict(
                asset=asset,
                old=previous,
                cik=code,
                issuer=k[1] if k else "",
                has_history=len(active) > 0,
                hist_end=active.end.max() if len(active) else "",
                name1=names.iloc[0] if len(names) else "",
                name2=names.iloc[-1] if len(names) else "",
                from_year=pub[pub.asset == asset].qd.min() if len(names) else "",
                linked_23=test,
            )
        )
    alt = pd.DataFrame(alias)
    alt.to_csv(D / "issuer_checks.csv", index=False)
    print("Calendar", len(alt), int(alt.has_history.sum()), int(alt.linked_23.sum()))
    freq = data.groupby(["id", data.filed.dt.year.rename("year")]).agg(
        events=("accession", "nunique"), filers=("cik", "nunique")
    )
    print(freq.events.describe().round(3).to_dict())


if __name__ == "__main__":
    basics()
