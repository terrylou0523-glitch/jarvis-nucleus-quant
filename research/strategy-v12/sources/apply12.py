"""Apply issuer-specific cross-checks, never use the fund's fair value as the traded price."""

import duckdb
import numpy as np
import pandas as pd
from evaluate import tag
from sec12 import D


def patch():
    book = pd.read_csv(D / "ids.csv")
    market = duckdb.sql(
        f"select id,d,cast(dt::date as varchar) as ending,price,sym,issuer,shares,sh from '{D}/market.parquet'"
    ).df()
    ids = {tag(v): v for v in market.id.unique()}
    q = market.set_index(["id", "ending"])
    for z in pd.read_csv(D.parent / "reviewed.csv").itertuples():
        n = z.n
        t = book.loc[n]
        assert (
            z.asof_date == t["asof"]
            and t["rank"] == z.rank
            and t["name"] == z.issuer
            and t.reason == "unconfirmed"
        )
        j = int(ids[z.security])
        book.loc[
            n,
            [
                "id",
                "cn",
                "co",
                "sym",
                "issuer",
                "sh",
                "d",
                "close",
                "fraction",
                "gap",
                "adj",
            ],
        ] = [j, None, None, None, None, np.nan, pd.NA, np.nan, np.nan, np.nan, np.nan]
        if (j, z.asof_date) not in q.index:
            assert n == 21974
            book.loc[n, "reason"] = "no_price"
            continue
        v = q.loc[(j, z.asof_date)]
        fraction = t.units / (v.shares * 1000)
        gap = abs(abs(v.price) - t.price)
        assert gap / t.price < 0.03 or n == 17850, (z, gap / t.price)
        assert fraction > 0.0 and fraction < 0.16, (z, fraction)
        book.loc[
            n,
            [
                "reason",
                "id",
                "d",
                "sh",
                "close",
                "fraction",
                "gap",
                "adj",
                "sym",
                "issuer",
            ],
        ] = [
            "reviewed",
            j,
            str(v.d)[:10],
            v.sh,
            v.price,
            fraction,
            gap,
            gap / t.price,
            v.sym,
            v.issuer,
        ]
    assert not book.duplicated(["asof", "id"]).any()
    assert len(book) == 30000 and book.reason.ne("unconfirmed").all()
    book["id"] = book.id.astype(int)
    book["security"] = book.id.map(tag)
    book["inside"] = (
        (book.gap <= 0.015) | (book.adj <= 0.0005) | (book.gap <= 510.0 / book.units)
    )
    missing = book[~book.inside]
    print(book.groupby("reason").size(), len(missing))
    print(
        "large",
        missing.loc[missing.adj > 0.01, ["asof", "name", "adj"]].to_string(index=False),
    )
    print("unmatched", book[book.close.isna()].name.to_list())
    book.to_csv(D / "book.csv", index=False)
    out = D.parent / "out"
    snapshot = book[["asof", "rank", "name", "security", "reason", "inside"]].copy()
    snapshot["gap_category"] = np.select(
        [
            book.close.isna(),
            book.inside,
            book.adj <= 0.005,
            book.adj <= 0.01,
            book.adj <= 0.03,
        ],
        ["absent", "within", "to0.5pct", "to1pct", "to3pct"],
        "above3pct",
    )
    snapshot.to_csv(
        out / "mapping.csv.gz", index=False, compression={"method": "gzip", "mtime": 0}
    )
    agg = (
        snapshot.groupby("asof")
        .agg(names=("security", "nunique"), within=("inside", "sum"))
        .reset_index()
    )
    a = (
        pd.read_csv(D / "reports.csv")
        .merge(pd.read_csv(D / "check.csv"), on=["asof", "public"])
        .merge(agg, on="asof")
    )
    assert a.names.eq(500).all() and len(a) == 60 and a.difference.eq(0).all()
    a.to_csv(out / "reports.csv", index=False)


if __name__ == "__main__":
    patch()
