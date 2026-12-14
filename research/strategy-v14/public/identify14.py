"""Locate dated SEC records for the extra company actions in the size replication."""

import os

import duckdb
import pandas as pd
from evaluate import tag
from size14 import OUT, V8, V13, D


def identify():
    q = duckdb.connect(config={"threads": "2", "memory_limit": "760MB"})
    z = pd.read_csv(OUT / "claims.csv")
    needs = (
        z[~z.verified]
        .sort_values("day")
        .drop_duplicates(["asset", "last_session"])
        .copy()
    )
    lookup = {tag(a): a for a in range(10000, 200000)}
    needs["id"] = needs.asset.map(lookup)
    needs["di"] = needs.last_session.str.replace("-", "").astype(int)
    q.register("wanted", needs)
    matches = q.sql(f"""select distinct w.id,w.asset,w.last_session,w.day as deadline,c.cik::int as cik,c.sec_company_name as name
 from wanted w join read_parquet('{V8}/investigation/gvkey_permco_permno.pq') g on g.lpermno=w.id and g.linktype in ('LC','LU','LS') and w.di between g.linkdt and coalesce(try_cast(g.linkenddt as int),20991231)
 join read_parquet('{V8}/investigation/cik_gvkey.pq')c on c.gvkey=g.gvkey and c.link_desc='Valid CIK-GVKEY Link'
 where w.di between coalesce(try_cast(c.link_start_date as int),19000101) and coalesce(try_cast(c.link_end_date as int),20991231)
 """).df()
    quote = q.sql(
        f"""select w.id,d,price,ret from wanted w left join '{os.environ["TAPE"]}' a on w.id=a.id and a.d=w.last_session::date"""
    ).df()
    q.register("links", matches)
    files = q.sql(
        f"""select w.id,w.asset,w.cik,w.name,n.day,n.file,n.form,n.content,n.document,n.day-w.last_session::date as gap from links w join read_csv('{V13}/in/notices.csv.gz') n on n.cik=w.cik and n.day between w.last_session::date-30 and w.deadline::date-1 order by w.asset,n.day"""
    ).df()
    rows = needs.merge(quote, on="id").merge(
        matches[["id", "cik", "name"]], on="id", how="left"
    )
    rows.to_csv(D / "cases.csv", index=False)
    files.to_csv(D / "docs.csv", index=False)
    print(
        "open",
        len(needs),
        "US SEC keys",
        matches.id.nunique(),
        "documents",
        files.id.nunique(),
    )
    print(
        rows[["id", "asset", "last_session", "name"]].to_string(
            index=False, max_colwidth=28, max_rows=12
        )
    )


if __name__ == "__main__":
    identify()
