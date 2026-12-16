"""Recover only a missing final close, from the provider's exact same dated bar."""

from datetime import UTC, date, datetime, timedelta
from math import isfinite
from zoneinfo import ZoneInfo

import pandas as pd

from app.screen_metadata import session_close

ET = ZoneInfo("America/New_York")
MATCH = ("Open", "High", "Low", "Volume")
END = ("Close", "Adj Close")


def complete_close(bars, day, fetch, symbol=None):
    """Overnight, a long chart can contain a blank last close despite final OHLCV.

    Never roll a prior day forward or interpolate an adjustment. An exact one-day
    request has to confirm the open, both extremes, volume and any available close.
    """
    if (
        not day
        or bars is None
        or bars.empty
        or not set(MATCH + END).issubset(bars.columns)
        or bars.index[-1].date().isoformat() != day
        or not bars.index.is_unique
        or not bars.index.is_monotonic_increasing
    ):
        return bars
    original = bars.iloc[-1]
    missing = [k for k in END if pd.isna(original[k])]
    if (
        not missing
        or any(pd.isna(original[k]) for k in MATCH)
        or original["Volume"] <= 0
    ):
        return bars
    if session_close(day) > datetime.now(UTC):
        return bars
    end = (date.fromisoformat(day) + timedelta(days=1)).isoformat()
    single = fetch(
        start=day,
        end=end,
        interval="1d",
        auto_adjust=False,
        timeout=10,
        raise_errors=True,
    )
    if (
        single is None
        or len(single) != 1
        or not set(MATCH + END).issubset(single.columns)
        or single.index.tz is None
        or single.index[0].tz_convert(ET).date().isoformat() != day
    ):
        return bars
    row = single.iloc[0]
    if (
        not all(isfinite(float(row[k])) and row[k] > 0 for k in MATCH + END)
        or any(original[k] != row[k] for k in MATCH + END if k not in missing)
        or not row["Low"] <= row["Close"] <= row["High"]
        or any(
            k in bars and k in single and original[k] != row[k]
            for k in ("Dividends", "Stock Splits")
        )
    ):
        return bars
    result = bars.copy()
    if not row["Low"] <= row["Open"] <= row["High"]:
        # Some US feeds exclude the opening auction from their reported range.
        # Use only the affected extreme confirmed by the exchange itself.
        from app.public_sources import exchange_candle

        key = "Low" if row["Open"] < row["Low"] else "High"
        official = exchange_candle(symbol, day) if symbol else None
        if (
            not official
            or abs(official["open"] - row["Open"]) > 0.0001
            or abs(official["close"] - row["Close"]) > 0.0001
            or official[key.lower()] != official["open"]
        ):
            return bars
        result.loc[bars.index[-1], key] = row["Open"]
        result.attrs["opening_extreme"] = {
            "field": key,
            "raw": float(row[key]),
            "verified": official["open"],
        }
    for key in missing:
        result.loc[bars.index[-1], key] = row[key]
    return result


def complete_panel(panel, day, ticker_factory):
    """Keep the original data intact for any symbol that cannot be reconciled."""
    if not isinstance(panel.columns, pd.MultiIndex) or panel.empty:
        return panel, []
    fixed = []
    level = 1 if "Close" in panel.columns.get_level_values(0) else 0
    for t in ("SPY", "IEF", "QQQ", "IWM", "^GSPC", "^SOX", "^VIX", "^IRX"):
        if t not in panel.columns.get_level_values(level):
            continue
        sub = panel.xs(t, axis=1, level=level)
        try:
            repaired = complete_close(
                sub,
                day,
                lambda symbol=t, **kwargs: ticker_factory(symbol).history(**kwargs),
                t,
            )
        except Exception as exc:  # noqa: BLE001 - preserve other symbols on provider errors.
            from app.data_services import limited

            if limited(exc) or getattr(exc, "code", None) in (403, 429):
                break
            continue
        if repaired is sub:
            continue
        if not fixed:
            panel = panel.copy()
        for k in ("High", "Low", *END):
            key = (t, k) if level == 0 else (k, t)
            panel.loc[panel.index[-1], key] = repaired[k].iloc[-1]
        fixed.append(t)
    return panel, fixed
