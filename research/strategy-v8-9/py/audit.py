"""Check omissions, calendars and duplicates against an alternative extract, without ranking stocks."""

import sys

import duckdb
import numpy as np


def check(tape, alt):
    db = duckdb.connect(
        config={
            "threads": "2",
            "memory_limit": "950MB",
            "preserve_insertion_order": "false",
        }
    )
    db.sql(f"CREATE VIEW stock AS SELECT * FROM '{tape}'")
    db.sql(
        f"CREATE VIEW other AS SELECT permno::int AS id,date::date AS d,try_cast(ret AS REAL) AS ret FROM '{alt}' WHERE shrcd in (10,11) and exchcd in (1,2,3)"
    )
    key = "hash(id,d,round(ret::double,6))"
    a = db.sql(f"""select d, count(*) n, count(price) quoted, count_if(price>0) traded, count(ret) usable, count_if(ret<-1) invalid, min(vw) m, max(vw) u,
 bit_xor({key}) FILTER(WHERE ret is not null) AS checksum from stock group by d order by d""").df()
    b = db.sql(
        f"select d, count(*) n, count(ret) usable,bit_xor({key}) FILTER(WHERE ret is not null) AS checksum from other group by d order by d"
    ).df()
    assert np.all(a.m == a.u) and not a.invalid.any()
    z = a.merge(b, how="outer", on="d", suffixes=("_main", "_alt"))
    z["diff"] = z.checksum_main.fillna(0) != z.checksum_alt.fillna(0)
    assert not z["diff"].any()
    print(
        "daily mismatches",
        z["diff"].sum(),
        len(z),
        z[["n_main", "n_alt", "usable_main", "usable_alt"]].sum(),
    )
    print(z[z["diff"]].head(2).to_string(index=False))
    print(
        "duplicates",
        db.sql(
            "select id,d,count(*) n from stock where year(d)<1970 group by id,d having n>1 limit 3"
        ).fetchall(),
    )
    z["year"] = z.d.dt.year
    z.groupby("year").agg(
        sessions=("n_main", "count"),
        records=("n_main", "sum"),
        quoted=("quoted", "sum"),
        traded=("traded", "sum"),
        usable=("usable_main", "sum"),
        alt_records=("n_alt", "sum"),
        alt_usable=("usable_alt", "sum"),
        different_dates=("diff", "sum"),
    ).to_csv("out/provider_check.csv")


if __name__ == "__main__":
    check(*sys.argv[1:])
