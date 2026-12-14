"""Recompute release multipliers. Run from strategy-v8-9 with PYTHONPATH=py."""

import os
from pathlib import Path

import duckdb
import numpy as np
from evaluate import tag
from payout import register


def additional_rows(src, dest):
    assert not dest.exists()
    db = duckdb.connect(
        config={
            "threads": "2",
            "memory_limit": "750MB",
            "preserve_insertion_order": "false",
        }
    )
    db.execute(
        """COPY (SELECT PERMNO AS id,date as d,SHRCD::tinyint AS sh,EXCHCD::tinyint AS ex,PRC AS price,TRY_CAST(RET AS FLOAT) AS ret,SHROUT AS shares
    FROM read_csv(?,header=true,columns={'PERMNO':'INTEGER','date':'DATE','SHRCD':'SMALLINT','EXCHCD':'SMALLINT','PRC':'REAL','RET':'VARCHAR','SHROUT':'REAL','vwretd':'DOUBLE'})
    WHERE NOT(shrcd IN (10,11) AND exchcd IN (1,2,3)) OR shrcd IS NULL OR exchcd IS NULL)TO 'in/others.parquet' (FORMAT PARQUET,COMPRESSION ZSTD)""",
        [str(src)],
    )
    db.close()


def rebuild():
    terms = register()
    keys = {
        v
        for r in terms.values()
        for v in [r.security, r.asset, r.second_asset]
        if isinstance(v, str) and v
    }
    other = Path(os.environ.get("OTHER_TYPES", "in/others.parquet"))
    if not other.exists():
        if other != Path("in/others.parquet"):
            raise FileNotFoundError(other)
        additional_rows(Path("in/us-daily.csv.gz"), other)
    db = duckdb.connect(config={"threads": "2", "memory_limit": "750MB"})
    db.read_parquet(str(other)).create_view("others")
    ids = db.sql(
        "select distinct id from 'in/tape.parquet' union select id from others"
    ).df()
    ids["token"] = ids.id.map(tag)
    assert ids.token.is_unique
    wanted = ids[ids.token.isin(keys)]
    assert set(wanted.token) == keys
    db.register("wanted", wanted)
    db.sql("""create temp table ticks as select t.*,w.token from
    (select id,d,price,ret,true as eligible from 'in/tape.parquet' union all select id,d,price,ret,false as eligible from others) t join wanted w using(id) where d>='1995-01-01'""")
    df = db.sql(
        "select token,d::varchar as d,price::double as px,ret::double as ret,eligible from ticks order by d"
    ).df()
    parts = {k: v for k, v in df.groupby("token")}
    checked = 0
    for k, row in terms.items():
        s = parts[k]
        end = s[s.eligible & s.d.between(row.last_session, row.release)]
        assert (end.px > 0).sum() == 1 and end.d.iloc[0] == row.last_session
        if row.evidence != "filings":
            continue
        book = end.px.iloc[0] * (1 + end.ret.iloc[1:].fillna(0)).prod()
        amount = row.cash_usd
        for asset, ratio in [
            (row.asset, row.ratio),
            (row.second_asset, row.second_ratio),
        ]:
            if not ratio:
                continue
            marks = parts[asset]
            eligible = marks[(marks.d > row.last_session) & (marks.px > 0)]
            first = eligible.iloc[0]
            assert row.quote_by == first.d
            amount += ratio * first.px
        assert np.isclose(amount / book, row.gross_recovery, rtol=2e-7, atol=1e-9), (
            row.issuer
        )
        checked += 1
    assert checked == 143
    print("Company-specific redemption ratios verified:", checked)


if __name__ == "__main__":
    rebuild()
