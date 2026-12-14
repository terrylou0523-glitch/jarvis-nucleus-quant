"""DoltHub cash/split adjustments. Preserve raw trading value and use ex-date only."""

from pathlib import Path

import duckdb
import pandas as pd
from acquire import symbols


def extract():
    con = duckdb.connect()
    con.execute("SET threads=2;SET memory_limit='1200MB'")
    out = Path("in/dolt")
    out.mkdir(exist_ok=True)
    universe = set(symbols()) | set(
        "YHOO ACT TSO FRX AAL WLTW WFMI SYMC BHI FISV".split()
    )
    allnames = pd.DataFrame({"ticker": sorted(s.replace("-", ".") for s in universe)})
    con.register("universe", allnames)
    con.execute(
        "CREATE VIEW p as SELECT * FROM 'in/prices_raw.parquet' SEMI JOIN universe USING(ticker)"
    )
    stmt = """SELECT p.date, p.ticker, open::double as op, p.close::double as px,volume,
 coalesce(d.amount,0)::double as div,coalesce(s.to_factor/s.for_factor,1)::double as split
 FROM p LEFT JOIN 'in/split.csv' s ON s.act_symbol=ticker AND s.ex_date=p.date
 LEFT JOIN 'in/dividend.csv' d ON d.act_symbol=ticker AND d.ex_date=p.date
 WHERE p.close>0 AND p.open>0 AND p.volume>0 ORDER BY ticker,date"""
    a = con.execute(stmt).df()
    assert not a.duplicated(["ticker", "date"]).any()
    a.ticker = a.ticker.astype("category")
    for t, b in a.groupby("ticker", observed=True, sort=False):
        path = out / (t.replace(".", "-") + ".csv.gz")
        if path.exists():
            continue
        b = b.set_index("date")
        # For ex-date d, one pre-ex share becomes split[d] shares. Approx. total
        # return via reinvestment on ex-date using adjusted-close convention.
        f = (1 - b["div"] * b["split"] / b.px.shift()) / b["split"]
        # A special event larger than prior market value cannot be inferred.
        f = f.where(f.gt(0), 1.0)
        a0 = f.iloc[::-1].cumprod().iloc[::-1].shift(-1, fill_value=1)
        df = pd.DataFrame(
            dict(
                adj_open=b.op * a0,
                adj_close=b.px * a0,
                close=b.px,
                volume=b.volume,
                div=b["div"],
                split=b["split"],
            )
        )
        df.to_csv(
            path,
            index_label="date",
            compression={"method": "gzip", "mtime": 0, "compresslevel": 1},
        )
    print(len(a), a.ticker.nunique())


if __name__ == "__main__":
    extract()
