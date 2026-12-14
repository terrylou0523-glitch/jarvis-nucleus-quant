import json
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd
from downloads import RENAME, aliases

old = Path("../strategy-v6/in")
src = np.load(old / "prices.npz")
n6 = set(src["names"])
p = Path("in/rosters.csv")


def owner(t, d, c):
    if t == "IR" and d < "2020-03-03":
        return "TT"
    if c == "44919P508":
        return "IAC_ORIG"
    if t == "WTR":
        return "WTRG"
    if t == "FRCB":
        return "FRC"
    return RENAME.get(t, t)


def roster():
    a = pd.read_csv(p)
    a.ticker = a.ticker.fillna(a.cusip.map(aliases))
    a["asset"] = [owner(r.ticker, r.asof, r.cusip) for r in a.itertuples()]
    return a


def files(t):
    k = t + ".csv.gz"
    return [s for s in (old / "ya" / k, Path("in/quotes") / k) if s.exists()]


def cashseries(a):
    a = a.drop_duplicates("date", keep=False).sort_values("date").set_index("date")
    assert a.index.is_unique and (a.close > 0).all()
    ratio = (1 - a["div"] * a.split / a.close.shift()) / a.split
    ratio = ratio.where(ratio > 0, 1.0)
    a["adj_close"] = a.close * ratio.iloc[::-1].cumprod().iloc[::-1].shift(
        -1, fill_value=1.0
    )
    return a.reset_index()


def extra_2026():
    path = Path("in/dolt")
    z = pd.DataFrame(
        [
            r
            for f in path.glob("prices*.json")
            for r in json.loads(f.read_bytes())["rows"]
        ]
    )
    if not len(z):
        return pd.DataFrame()
    z = z.rename(columns={"act_symbol": "ticker"})
    z["close"] = z.close.astype(float)
    z["volume"] = z.volume.astype(float)
    z = z[["ticker", "date", "close", "volume"]]
    for k in ["dividend", "split"]:
        df = pd.DataFrame(json.loads((path / (k + ".json")).read_bytes())["rows"])
        if not len(df):
            z["div" if k == "dividend" else "split"] = 0.0 if k == "dividend" else 1.0
            continue
        df = df.rename(
            columns={"act_symbol": "ticker", "ex_date": "date", "amount": "div"}
        )
        if k == "split":
            df["split"] = df.to_factor.astype(float) / df.for_factor.astype(float)
        key = "div" if k == "dividend" else "split"
        z = z.merge(df[["ticker", "date", key]], how="left", validate="1:1")
        z[key] = z[key].astype(float).fillna(0 if k == "dividend" else 1)
    return z


def build():
    a = roster()
    print(
        "assets",
        a.asset.nunique(),
        "dup",
        a.duplicated(["asof", "asset"]).sum(),
        flush=True,
    )
    names = sorted(
        set(a.asset) | set(a.ticker) | {"MTCH", "IAC", "FRC", "WTR", "WTRG", "BRK-B"}
    )
    names = [s.replace("-", ".") for s in names if "_OLD" not in s and "_ORIG" not in s]
    ids = pd.DataFrame({"ticker": names})
    d = duckdb.connect(config={"threads": 2, "memory_limit": "680MB"})
    d.register("ids", ids)
    quotes = d.sql(
        """select strftime(p.date,'%Y-%m-%d') as date, replace(p.ticker,'.','-') as ticker, p.close::double as close,p.volume::double as volume,coalesce(div.amount,0)::double as div,coalesce(s.to_factor/s.for_factor,1)::double as split from (select * from '../strategy-v6/in/prices_raw.parquet' semi join ids using(ticker) where date>='2017-11-01' and close>0 and volume>0) p left join '../strategy-v6/in/dividend.csv' div on p.ticker=div.act_symbol and p.date=div.ex_date left join '../strategy-v6/in/split.csv' s on p.ticker=s.act_symbol and p.date=s.ex_date order by 2,1"""
    ).df()
    extra = extra_2026()
    june = (
        pd.DataFrame(json.loads(Path("in/dolt/june.json").read_bytes())["rows"])
        .rename(columns={"act_symbol": "ticker"})[["date", "ticker", "close", "volume"]]
        .astype({"close": float, "volume": float})
    )
    june["div"] = 0.0
    june["split"] = 1.0
    quotes = pd.concat([quotes, june], ignore_index=True)
    if len(extra):
        b = quotes.merge(extra, on=["date", "ticker"])
        print("overlap", len(b), "max diff", abs(b.close_x - b.close_y).max())
        quotes = pd.concat(
            [quotes, extra[extra.date > "2026-01-28"]], ignore_index=True
        )
    out = Path("in/raw")
    out.mkdir(exist_ok=True)
    for name, g in quotes.groupby("ticker"):
        x = cashseries(g)
        x.to_csv(
            out / (name + ".csv.gz"),
            index=False,
            compression={"method": "gzip", "mtime": 0, "compresslevel": 1},
        )
    print(
        "source",
        len(quotes),
        quotes.ticker.nunique(),
        "missing",
        set(a.asset) - set(quotes.ticker) - n6,
        flush=True,
    )


if __name__ == "__main__":
    build()
