"""Use fields already returned by the full-market quote page for repeat issuers."""

from datetime import UTC, datetime, timedelta
from math import isfinite
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")


def snapshot(row):
    return {
        k: row[k]
        for k in (
            "symbol",
            "shortName",
            "exchange",
            "currency",
            "financialCurrency",
            "regularMarketTime",
            "regularMarketPrice",
            "marketCap",
            "sharesOutstanding",
            "bid",
            "ask",
            "bidTime",
            "askTime",
            "earningsTimestamp",
            "earningsTimestampStart",
            "epsForward",
            "nextFiscalYearEnd",
        )
        if row.get(k) is not None
    }


def number(value):
    return type(value) in (int, float) and isfinite(value)


def same_session_info(quote, previous, session, close, now):
    """Return None on a disagreement, so the provider makes its usual full query.

    This path only runs after the adjusted price overlap and same-day SEC
    filing checks. The screen never supplies historical candles or statements.
    """
    if not quote or not previous or not previous.security or not previous.daily_bars:
        return None
    old = previous.security
    if (
        previous.source != "yfinance"
        or old.get("ticker") != previous.ticker
        or quote.get("symbol") != previous.ticker
        or not quote.get("exchange")
        or quote["exchange"] != old.get("exchange")
        or not quote.get("shortName")
        or quote["shortName"] != old.get("company_name")
        or old.get("gics_sector") in (None, "", "Unknown")
        or old.get("currency") != "USD"
        or quote.get("currency") != "USD"
        or quote.get("financialCurrency") != "USD"
    ):
        return None
    try:
        stamp = datetime.fromtimestamp(quote["regularMarketTime"], ET)
        if (
            stamp.date().isoformat() != session
            or stamp > now
            or stamp.hour != 16
            or stamp.minute > 5
            or not 0
            < (
                stamp.date()
                - datetime.fromisoformat(previous.daily_bars[-1]["trade_date"]).date()
            ).days
            <= 8
        ):
            return None
        price, shares, cap = (
            quote[k] for k in ("regularMarketPrice", "sharesOutstanding", "marketCap")
        )
        if not all(number(x) and x > 0 for x in (price, close, shares, cap)):
            return None
        if abs(price - close) > 0.005 or abs(price * shares / cap - 1) > 0.01:
            return None
        # Do not infer a new EPS horizon or carry across an old estimate.
        # Changes require a fresh issuer-level estimate and fiscal year.
        forward = quote.get("epsForward")
        horizon = quote.get("nextFiscalYearEnd")
        if forward is None and old.get("eps_forward") is not None:
            return None
        if forward is not None:
            if not number(forward):
                return None
            if horizon is None:
                if forward != old.get("eps_forward"):
                    return None
                horizon = old.get("eps_period")
            if not number(horizon) or datetime.fromtimestamp(
                horizon, UTC
            ) <= now + timedelta(days=1):
                return None
        for field in ("earningsTimestampStart", "earningsTimestamp", "bid", "ask"):
            if field in quote and not number(quote[field]):
                return None
        return dict(
            quote,
            sector=old["gics_sector"],
            industry=old.get("gics_industry") or "",
            forwardEps=forward,
            nextFiscalYearEnd=horizon,
        )
    except (KeyError, ValueError, TypeError, OSError, OverflowError):
        return None
