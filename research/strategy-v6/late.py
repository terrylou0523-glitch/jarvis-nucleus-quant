"""Append raw ex-date adjusted continuation for the stocks that disappeared in 2026."""

import json
from pathlib import Path

import pandas as pd


def unpack():
    p = Path("discover")
    outdir = Path("in/extra")
    outdir.mkdir(exist_ok=True)

    def collect(files):
        return pd.DataFrame(
            [r for f in files for r in json.loads(f.read_bytes())["rows"]]
        )

    a = collect(sorted(p.glob("db_exact*.json")))
    div = collect([p / "db_dividend.json", p / "db_exdivTECH.json"])
    split = collect([p / "db_split.json", p / "db_exsplitTECH.json"])
    assert not a.duplicated(["date", "act_symbol"]).any()
    a = a[a.date >= "2026-01-23"].copy()
    a = a[
        a.act_symbol.isin("AES AVB CTRA DAY EA EQR HOLX KVUE WBD TECH".split())
    ].copy()
    assert not split.act_symbol.isin(a.act_symbol).any()
    div = div.rename(columns={"ex_date": "date"})
    a = a.merge(div, how="left", on=["act_symbol", "date"], validate="1:1")
    for t, b in a.groupby("act_symbol"):
        b = b.set_index("date").sort_index()
        d = b["amount"].astype(float).fillna(0.0)
        c = b.close.astype(float)
        s = (1 - d / c.shift()).fillna(1.0)
        f = s.iloc[::-1].cumprod().iloc[::-1].shift(-1, fill_value=1.0)
        z = pd.DataFrame(
            {
                "adj_open": b.open.astype(float) * f,
                "adj_close": c * f,
                "close": c,
                "volume": b.volume.astype(int),
                "div": d,
                "split": 1.0,
            }
        )
        assert z.index[0] == "2026-01-23" and (z.adj_close > 0).all()
        z.to_csv(
            outdir / (t + ".csv.gz"),
            index_label="date",
            compression={"method": "gzip", "mtime": 0},
        )
        print(t, len(z), z.index[-1])


if __name__ == "__main__":
    unpack()
