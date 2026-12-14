"""Download and check Jarvis ETF regime research inputs, in exchange-local dates.

Yahoo Finance via yfinance, current vintage. Levels are adjusted for splits and
distributions, for return ratios and scale-invariant indicators only. They are
not as-traded quotes, historical-vintage data or a record of real fills.
IRX is the bank-discount rate in percentage points. Missing rates stay blank.
"""

from __future__ import annotations

import argparse
from datetime import date, datetime, timedelta
import hashlib
import json
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import yfinance as yf

START = "2002-01-01"
END = "2026-12-11"
FIRST_IEF = "2002-07-30"
ET = ZoneInfo("America/New_York")


def _history(symbol: str, start: str, end_exclusive: str) -> pd.DataFrame:
    ticker = yf.Ticker(symbol)
    bars = ticker.history(
        start=start,
        end=end_exclusive,
        interval="1d",
        auto_adjust=False,
        actions=True,
        keepna=True,
        repair=False,
        prepost=False,
        timeout=20,
    )
    if bars is None or bars.empty:
        raise ValueError(f"Missing Yahoo daily series for {symbol}")
    meta = ticker.history_metadata
    timezone = "America/Chicago" if symbol == "^IRX" else "America/New_York"
    expected = {
        "symbol": symbol,
        "currency": "USD",
        "exchangeTimezoneName": timezone,
        "instrumentType": "INDEX" if symbol == "^IRX" else "ETF",
    }
    if any(meta.get(k) != v for k, v in expected.items()) or bars.index.tz is None:
        raise ValueError(f"Unverified instrument or timezone for {symbol}")
    # Keep the original local session key even across daylight saving changes.
    bars.index = bars.index.tz_convert(timezone).tz_localize(None).normalize()
    if (
        not bars.index.is_unique
        or not bars.index.is_monotonic_increasing
        or bars.index[0] < pd.Timestamp(start)
        or bars.index[-1] >= pd.Timestamp(end_exclusive)
        or (bars.index.day_of_week >= 5).any()
    ):
        raise ValueError(f"Invalid session dates for {symbol}")
    return bars


def _etf(symbol: str, bars: pd.DataFrame) -> tuple[pd.DataFrame, dict]:
    prices = bars[["Open", "High", "Low", "Close", "Adj Close", "Volume"]]
    if not np.isfinite(prices).all().all() or (prices <= 0).any().any():
        raise ValueError(f"Missing or nonpositive price or volume for {symbol}")
    if (prices[["Open", "Close"]].max(axis=1) > prices["High"]).any() or (
        prices[["Open", "Close"]].min(axis=1) < prices["Low"]
    ).any():
        raise ValueError(f"Inconsistent OHLC range for {symbol}")
    factor = bars["Adj Close"] / bars["Close"]
    distributions = bars["Dividends"] + bars.get("Capital Gains", 0.0)
    splits = bars["Stock Splits"]
    if (
        not np.isfinite(distributions).all()
        or not np.isfinite(splits).all()
        or (distributions < 0).any()
        or (splits < 0).any()
    ):
        raise ValueError(f"Invalid corporate actions for {symbol}")
    # Yahoo's OHLC series already accounts for splits. Never multiply by
    # the split ratio again. A cash ex-date changes the adjustment factor.
    expected = 1 / (1 - distributions / bars["Close"].shift())
    residual = (factor / factor.shift() - expected).iloc[1:].abs()
    if not np.isfinite(residual).all() or (residual > 1e-5).any():
        raise ValueError(f"Unreconciled distribution adjustment for {symbol}")
    out = pd.DataFrame(
        {
            f"{symbol}_open": bars["Open"] * factor,
            f"{symbol}_close": bars["Adj Close"],
        }
    )
    return out, {
        "first": bars.index[0].date().isoformat(),
        "last": bars.index[-1].date().isoformat(),
        "sessions": len(bars),
        "distributions": int(distributions.ne(0).sum()),
        "splits": int(splits.ne(0).sum()),
        "max_adjustment_error": float(residual.max()) if len(residual) else None,
    }


def daily_prices(start: str, end: str) -> pd.DataFrame:
    """Return one row per SPY session, inclusive dates, no fabricated prices."""
    first, last = date.fromisoformat(start), date.fromisoformat(end)
    now = datetime.now(ET)
    if last < first or last > now.date() or (last == now.date() and now.hour < 16):
        raise ValueError("Request a completed interval of US trading sessions")
    until = (last + timedelta(days=1)).isoformat()
    audit = {"source": "Yahoo Finance", "yfinance": yf.__version__}
    data, audit["SPY"] = _etf("SPY", _history("SPY", start, until))
    for symbol in ("QQQ", "IEF"):
        valid = data.index
        if symbol == "IEF":
            valid = valid[valid >= pd.Timestamp(FIRST_IEF)]
            if valid.empty:
                data["IEF_open"] = data["IEF_close"] = np.nan
                continue
        prices, audit[symbol] = _etf(symbol, _history(symbol, start, until))
        if not prices.index.equals(valid):
            raise ValueError(f"{symbol} does not match the SPY session calendar")
        data = data.join(prices, how="left")
    rates = _history("^IRX", start, until)["Close"].reindex(data.index)
    if not rates.dropna().between(-5, 30).all():
        raise ValueError("Invalid 13-week bill discount rate")
    data["IRX"] = rates
    audit["IRX"] = {
        "negative": int((rates < 0).sum()),
        "missing": rates.index[rates.isna()].strftime("%Y-%m-%d").tolist(),
    }
    data.index = data.index.strftime("%Y-%m-%d")
    data = data.rename_axis("date").reset_index()
    data.attrs["audit"] = audit
    return data


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start", default=START)
    parser.add_argument("--end", default=END)
    parser.add_argument("--out", type=Path, default=Path("/tmp/regime-prices.csv"))
    args = parser.parse_args()
    data = daily_prices(args.start, args.end)
    if (args.start, args.end) == (START, END) and (
        len(data) != 6277
        or data.iloc[0]["date"] != "2002-01-02"
        or data.iloc[-1]["date"] != END
        or data["IEF_close"].count() != 6133
    ):
        raise ValueError("Historical sample coverage changed. Review before reuse.")
    body = data.to_csv(index=False, lineterminator="\n").encode("utf-8")
    args.out.write_bytes(body)
    print(
        json.dumps({**data.attrs["audit"], "sha256": hashlib.sha256(body).hexdigest()})
    )


if __name__ == "__main__":
    main()
