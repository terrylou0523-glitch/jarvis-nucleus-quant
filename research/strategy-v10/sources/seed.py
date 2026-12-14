"""Build the three inputs shared with the locked V6 and V8 jobs."""

import shutil
from pathlib import Path

import yfinance as yf

paths = Path("in")
paths.mkdir(exist_ok=True)
shutil.copyfile("../strategy-v6/out/identities.csv", paths / "membership.csv")
shutil.copyfile("../strategy-v8-9/in/ff.dat", paths / "ff.dat")
q = yf.Ticker("VTI").history(
    start="2010-01-01", end="2026-12-12", auto_adjust=False, timeout=30
)
q.index = q.index.strftime("%Y-%m-%d")
assert q.index.is_unique and q.index[-1] == "2026-12-11" and len(q) == 4262
q["Adj Close"].to_csv(
    paths / "VTI.csv.gz",
    header=["adj_close"],
    index_label="date",
    compression={"method": "gzip", "mtime": 0},
)
