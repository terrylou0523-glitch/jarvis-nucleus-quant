"""Gather adjusted daily prices, retaining unavailable symbols and rejecting partial volume/price matches."""

from pathlib import Path
import sys, time, logging, json, hashlib
from concurrent.futures import ThreadPoolExecutor
from threading import Lock, Event
import pandas as pd, numpy as np
import yfinance as yf
import datetime

p = Path("prices")
p.mkdir(exist_ok=True)
lock = Lock()
halt = Event()
next_call = 0


def get(t):
    global next_call
    path = p / (t + ".csv.gz")
    if path.exists():
        return "cached"
    if halt.is_set():
        return "skipped"
    with lock:
        time.sleep(max(0, next_call - time.monotonic()))
        next_call = time.monotonic() + 0.36
    try:
        tk = yf.Ticker(t)
        bars = tk.history(
            start="2013-01-01",
            end="2026-08-19",
            timeout=12,
            auto_adjust=False,
            raise_errors=True,
        )
        md = tk.history_metadata
        if (
            bars.empty
            or md.get("symbol", "").upper() != t
            or md.get("currency") != "USD"
            or md.get("exchangeTimezoneName") != "America/New_York"
            or md.get("instrumentType") not in ("EQUITY", "ETF")
        ):
            raise ValueError("instrument mismatch")
        a = bars["Adj Close"] / bars["Close"]
        df = pd.DataFrame(
            dict(
                adj_open=bars.Open * a,
                adj_close=bars["Adj Close"],
                close=bars.Close,
                volume=bars.Volume,
                div=bars.Dividends,
                split=bars["Stock Splits"],
            )
        )
        df.index = df.index.strftime("%Y-%m-%d")
        assert df.index.is_unique and df.index.is_monotonic_increasing
        df.to_csv(path, index_label="date", compression={"method": "gzip", "mtime": 0})
        return "ok"
    except Exception as exc:
        if (
            "429" in str(exc)
            or "too many requests" in str(exc).lower()
            or "rate limit" in str(exc).lower()
        ):
            halt.set()
        return type(exc).__name__ + " " + str(exc)[:90]


if __name__ == "__main__":
    logging.getLogger("yfinance").setLevel(logging.CRITICAL)
    names = ["SPY"] + sorted(set(pd.read_csv("universe.csv").ticker))
    report = {}
    with ThreadPoolExecutor(3) as pool:
        for i, (t, out) in enumerate(zip(names, pool.map(get, names))):
            report[t] = out
            if i % 40 == 0:
                print(
                    i,
                    t,
                    out,
                    pd.Series(report).isin(["ok", "cached"]).sum(),
                    flush=True,
                )
                Path("price_log.json").write_text(json.dumps(report))
    Path("price_log.json").write_text(json.dumps(report))
    print(pd.Series(report).value_counts().head())
