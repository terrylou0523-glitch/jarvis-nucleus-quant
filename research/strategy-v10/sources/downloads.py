import hashlib
import sys
import time
from pathlib import Path

import pandas as pd
import yfinance as yf

sys.path.insert(0, "../strategy-v6")
from identities import RENAME

aliases = {
    "84615Q103": "SPCX",
    "438516205": "HON",
    "43849R105": "HONA",
    "G2004J103": "CCL",
    "26614N201": "DD",
    "314352105": "FDXF",
    "30233Q108": "XOM",
    "30609A109": "OKE",
}


def input_names():
    x = pd.read_csv("in/rosters.csv")
    x.ticker = x.ticker.fillna(x.cusip.map(aliases))
    assert x.ticker.notna().all()
    return sorted({RENAME.get(k, k) for k in x.ticker})


def loadq(t):
    p = Path("in/quotes", t + ".csv.gz")
    if p.exists():
        return
    try:
        z = yf.Ticker(t).history(
            start="2017-11-01",
            end="2026-12-12",
            auto_adjust=False,
            timeout=16,
            raise_errors=True,
        )
        if z.empty:
            print("missing", t, flush=True)
            return
        z.index = z.index.strftime("%Y-%m-%d")
        assert z.index.is_unique
        u = z[
            ["Open", "Close", "Adj Close", "Dividends", "Stock Splits", "Volume"]
        ].copy()
        u["adj_open"] = u.Open * u["Adj Close"] / u["Close"]
        u = u.rename(
            columns={
                "Close": "close",
                "Adj Close": "adj_close",
                "Dividends": "div",
                "Stock Splits": "split",
                "Volume": "volume",
            }
        ).drop(columns="Open")
        u.to_csv(p, compression={"method": "gzip", "mtime": 0}, index_label="date")
        print(
            t,
            len(z),
            z.index[0],
            z.index[-1],
            hashlib.sha256(p.read_bytes()).hexdigest(),
            flush=True,
        )
    except Exception as e:
        print("failed", t, type(e).__name__, str(e)[:98], flush=True)
        if "RateLimit" in type(e).__name__:
            raise
    time.sleep(0.75)


def jobs():
    v = Path("../strategy-v6/in")
    names = ["^GSPC", "VTI", "^IRX"] + [
        a for a in input_names() if not (v / "ya" / (a + ".csv.gz")).is_file()
    ]
    return names


if __name__ == "__main__":
    Path("in/quotes").mkdir(parents=True, exist_ok=True)
    q = jobs() if not sys.argv[1:] else sys.argv[1:]
    print("jobs", len(q))
    for t in q:
        loadq(t)
