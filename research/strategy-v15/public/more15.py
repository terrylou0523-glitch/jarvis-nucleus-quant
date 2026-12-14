"""Download missing daily histories, without altering the preselected capitalization pool."""

import hashlib
import sys
import time

import numpy as np
import pandas as pd
import yfinance as yf
from companies15 import V6
from months15 import V10, D


def fetch(t):
    out = D / "quotes"
    dest = out / (t + ".csv.gz")
    if any(
        (folder / dest.name).exists()
        for folder in (V6 / "in/ya", V10 / "in/quotes", out)
    ):
        return
    try:
        q = yf.Ticker(t).history(
            start="2020-10-01",
            end="2026-12-12",
            auto_adjust=False,
            timeout=16,
            raise_errors=True,
        )
        if not len(q):
            print(t, "empty")
            return
        q.index = q.index.strftime("%Y-%m-%d")
        assert q.index.is_unique
        a = q[["Close", "Adj Close", "Dividends", "Stock Splits", "Volume"]].copy()
        a.columns = ["close", "adj_close", "div", "split", "volume"]
        a.to_csv(dest, index_label="date", compression={"method": "gzip", "mtime": 0})
        print(
            t,
            len(a),
            a.index[0],
            a.index[-1],
            hashlib.sha256(dest.read_bytes()).hexdigest(),
            flush=True,
        )
    except Exception as err:
        print(t, type(err).__name__, str(err)[:55], flush=True)
        if "RateLimit" in type(err).__name__ or "429" in str(err):
            raise
    time.sleep(1.25)


def run():
    (D / "quotes").mkdir(exist_ok=True)
    universe = pd.read_csv(
        D / "capital.csv.gz", usecols=["cap_n", "asset", "n"], keep_default_na=False
    )
    known = set(np.load(V10 / "in/resolved.npz")["names"])
    want = (
        set(
            universe.loc[
                pd.to_numeric(universe.cap_n, errors="coerce").le(500)
                | universe.n.le(550),
                "asset",
            ]
        )
        - known
        - {""}
    )
    for name in sys.argv[1:] or sorted(want):
        fetch(name)


if __name__ == "__main__":
    run()
