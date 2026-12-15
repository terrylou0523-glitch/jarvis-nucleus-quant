"""Public daily series for the reversal study. Never use chart metadata as a bar."""

import hashlib
import json
import os
from datetime import datetime
from urllib.parse import quote
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
from inputs16 import DATA, OUT, panel

USA = ("SPY", "QQQ", "IWM", "DIA")
ABROAD = ("EWH", "EWJ", "EWG", "EWU", "EWA", "EWC")
HOLDOUT = ("EWT", "EWY", "INDA", "EWI", "EWQ", "EWN", "EWS", "EWZ")
INDICES = (
    "GSPC",
    "IXIC",
    "HSI",
    "GDAXI",
    "FTSE",
    "N225",
    "AXJO",
    "GSPTSE",
    "DJI",
    "RUT",
    "FCHI",
    "STOXX50E",
)
END = "2026-12-14"
FRED = {"GSPC": ("SP500", "fredsp"), "IXIC": ("NASDAQCOM", "fredix")}


def fetch(path, url):
    if not path.is_file():
        path.parent.mkdir(parents=True, exist_ok=True)
        req = Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urlopen(req, timeout=45) as response:
            content = response.read()
        temp = path.with_suffix(".pending")
        temp.write_bytes(content)
        os.replace(temp, path)
    return path.read_bytes()


def load(symbol):
    etf = symbol in USA + ABROAD + HOLDOUT
    code = symbol if etf else "^" + symbol
    url = (
        "https://query1.finance.yahoo.com/v8/finance/chart/"
        + quote(code, safe="")
        + "?period1=0&period2=1797292800&interval=1d"
    )
    raw = fetch(DATA / (symbol + ".d1"), url)
    q = json.loads(raw)["chart"]["result"][0]
    assert q["meta"]["symbol"] == code
    tz = ZoneInfo(q["meta"]["exchangeTimezoneName"])
    bars = (
        q["indicators"]["adjclose"][0]["adjclose"]
        if etf
        else q["indicators"]["quote"][0]["close"]
    )
    t = [
        datetime.fromtimestamp(stamp, tz=tz).date().isoformat()
        for stamp in q["timestamp"]
    ]
    rows = {
        d: float(p) for d, p in zip(t, bars, strict=True) if d <= END and p and p > 0
    }
    assert len(rows) == sum(1 for d, p in zip(t, bars) if d <= END and p and p > 0)
    s = pd.Series(rows, name=symbol).sort_index()
    assert s.index.is_unique and np.isfinite(s).all() and (s > 0).all()
    meta = dict(
        symbol=symbol,
        kind="etf_adjusted" if etf else "index",
        start=s.index[0],
        end=s.index[-1],
        sessions=len(s),
        timezone=str(tz),
        omitted=sum(d <= END for d in t) - len(s),
        sha256=hashlib.sha256(raw).hexdigest(),
        url=url,
    )
    return s, meta


def control(symbol):
    ticker, file = FRED[symbol]
    url = "https://fred.stlouisfed.org/graph/fredgraph.csv?id=" + ticker
    path = DATA / (file + ".raw")
    raw = fetch(path, url)
    d = pd.read_csv(path, index_col=0)[ticker].dropna().loc[:END]
    assert d.index.is_unique and d.index.is_monotonic_increasing and d.min() > 0
    return d, dict(
        symbol=ticker,
        kind="reference",
        start=d.index[0],
        end=d.index[-1],
        sessions=len(d),
        url=url,
        sha256=hashlib.sha256(raw).hexdigest(),
    )


def series():
    all_prices = {}
    sources, checks = [], []
    for key in USA + ABROAD + INDICES:
        p, meta = load(key)
        sources.append(meta)
        all_prices[key] = p
        if key in FRED:
            ref, note = control(key)
            sources.append(note)
            all_prices["FRED_" + key] = ref
            x = pd.concat([p, ref], axis=1).loc[
                max(p.index[0], ref.index[0]) : min(p.index[-1], ref.index[-1])
            ]
            err = (x.iloc[:, 0] / x.iloc[:, 1] - 1).abs().dropna()
            checks.append(
                dict(
                    ticker=key,
                    type="close",
                    reference=ref.name,
                    start=x.index[0],
                    end=x.index[-1],
                    paired=len(err),
                    only_first=x.iloc[:, 1].isna().sum(),
                    only_reference=x.iloc[:, 0].isna().sum(),
                    over_1bp=(err > 1e-4).sum(),
                    max_abs_error=err.max(),
                    max_day=err.idxmax(),
                )
            )
    p = panel("sp500")
    spy = pd.Series(p.returns[:, p.spy], index=p.days).iloc[1:]
    recent = (
        all_prices["SPY"].pct_change(fill_method=None).loc[spy.index[0] : spy.index[-1]]
    )
    diff = (recent - spy).abs().dropna()
    checks.append(
        dict(
            ticker="SPY",
            type="day_return",
            reference="v15 (same provider)",
            start=spy.index[0],
            end=spy.index[-1],
            paired=len(diff),
            only_first=len(recent.index.difference(spy.index)),
            only_reference=len(spy.index.difference(recent.index)),
            over_1bp=(diff > 1e-4).sum(),
            max_abs_error=diff.max(),
            max_day=diff.idxmax(),
        )
    )
    OUT.mkdir(exist_ok=True, parents=True)
    pd.DataFrame(sources).to_csv(OUT / "prices_manifest.csv", index=False)
    pd.DataFrame(checks).to_csv(OUT / "prices_checks.csv", index=False)
    return all_prices


if __name__ == "__main__":
    p = series()
    print((OUT / "prices_checks.csv").read_text())
