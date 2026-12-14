"""Rebuild only the symbols, identity links and interval audit. No present-day sectors in the tests."""

import hashlib
import pandas as pd
from pathlib import Path

x = pd.read_csv("sp500_ticker_start_end.csv")
x = x[x.end_date.fillna("9999") >= "2014-01-01"].rename(columns={"ticker": "Symbol"})
links = pd.concat([pd.read_csv("list.csv"), pd.read_csv("sp500.csv")]).drop_duplicates(
    "Symbol"
)
out = x.merge(links, on="Symbol", how="left")
out["ticker"] = out.Symbol.str.replace(".", "-", regex=False)
data = out.to_csv(index=False).encode()
assert hashlib.sha256(data).hexdigest() == next(
    line.split()[0]
    for line in Path("before_holdout.sha256").read_text().splitlines()
    if line.endswith(" universe.csv")
)
Path("universe.csv").write_bytes(data)
