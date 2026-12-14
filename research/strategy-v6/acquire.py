"""Fetch USD regular sessions. Respect throttling and stop batch on rate limits."""

import json
import logging
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event, Lock

import pandas as pd
import yfinance as yf

D = Path("in")
P = D / "ya"
P.mkdir(parents=True, exist_ok=True)
CORE = "SPY QQQ IEF IWM DIA VTI VUG VTV RSP MDY EFA EEM VNQ IYZ GLD IAU TLT SHY HYG LQD TIP BIL"
SECTOR = "XLB XLE XLF XLI XLK XLP XLU XLV XLY"
INDUSTRY = "XBI XES XHB XME XOP XPH XRT XSD KBE KIE KRE IBB IGV IYW IYF IYJ IYK IYC IYT IYM IDU IYE IYH IYR IYF IAK IAT ITA ITB IHE IHF IHI IEZ IEO IGN IAI SOXX SMH OIH PPH BBH"
CONTROL = "SPLV MTUM QUAL USMV VGT VIG SCHG VOO SCHD IWF IWD IWB IWO IWS IWP XLC XLRE VOOG VXF IVV RWL"
ETFS = sorted(set((" ".join([CORE, SECTOR, INDUSTRY, CONTROL])).split()))
lock = Lock()
halt = Event()
next_call = 0


def get(t):
    global next_call
    path = P / (t + ".csv.gz")
    if path.exists():
        return "cached"
    if halt.is_set():
        return "skipped"
    with lock:
        time.sleep(max(0, next_call - time.monotonic()))
        next_call = time.monotonic() + 0.48
    try:
        tk = yf.Ticker(t)
        bars = tk.history(
            start="2001-01-01",
            end="2026-12-12",
            timeout=14,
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
        return type(exc).__name__ + " " + str(exc)[:78]


def symbols():
    df = pd.read_csv(D / "membership.csv")
    s = set(df.loc[df.end_date.fillna("9999") > "2006-01-01", "ticker"])
    links = (
        set(pd.read_csv(D / "extra.csv").ticker)
        if (D / "extra.csv").exists()
        else set()
    )
    return ETFS + sorted((s | links) - set(ETFS))


if __name__ == "__main__":
    logging.getLogger("yfinance").setLevel(logging.CRITICAL)
    names = symbols()
    report = {}
    with ThreadPoolExecutor(3) as pool:
        for i, (t, out) in enumerate(zip(names, pool.map(get, names))):
            report[t] = out
            if i % 50 == 0:
                print(
                    i,
                    len(names),
                    t,
                    out,
                    pd.Series(report).isin(["ok", "cached"]).sum(),
                    flush=True,
                )
                (D / "ya_log.json").write_text(json.dumps(report))
    (D / "ya_log.json").write_text(json.dumps(report))
    print(pd.Series(report).str.split().str[0].value_counts())
