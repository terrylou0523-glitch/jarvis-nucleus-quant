"""Use fields already returned by the full-market quote page for repeat issuers."""

from datetime import UTC, datetime, timedelta
from functools import lru_cache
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


@lru_cache(maxsize=32)
def session_close(day):
    import exchange_calendars

    return exchange_calendars.get_calendar("XNYS").session_close(day).to_pydatetime()


@lru_cache(maxsize=32)
def session_open(day):
    import exchange_calendars

    return exchange_calendars.get_calendar("XNYS").session_open(day).to_pydatetime()


def regular_session(stamp):
    day = stamp.astimezone(ET).date().isoformat()
    try:
        return session_open(day) <= stamp < session_close(day)
    except ValueError:
        return False  # Not a trading day.


def at_close(stamp, session, now):
    close = session_close(session)
    return close <= stamp <= min(now, close + timedelta(minutes=5))


def closing_extreme(ticker, bar, quote, session, official, now):
    """An auction print may also be the session high or low.

    Require the exchange close to equal that exact extreme in a separate
    regular-session quote. No intraday or recovered candles qualify. Keep
    the provider candle unchanged until the caller commits both fields.
    """
    if not quote or quote.get("chart_attempted") or quote.get("restored_fields"):
        return None
    try:
        if (
            bar["ticker"] != ticker
            or bar["trade_date"] != session
            or quote["listing"]["listing_symbol"] != ticker
            or quote["currency"] != "USD"
            or not at_close(
                datetime.fromtimestamp(quote["quote_time"], UTC), session, now
            )
        ):
            return None
        op, lo, hi, raw = (
            bar[k] for k in ("open_price", "low_price", "high_price", "close_price")
        )
        opening, low, high, screen = (
            quote[k] for k in ("open", "low", "high", "price")
        )
        if not all(
            number(x) and x > 0
            for x in (op, lo, hi, raw, opening, low, high, screen, official)
        ):
            return None
        # The provider stores candles to four decimals. Only permit binary
        # rounding error on the other prints, never on the auction price.
        if (
            not lo <= min(op, raw) <= max(op, raw) <= hi
            or not low <= min(opening, screen) <= max(opening, screen) <= high
            or abs(screen - raw) > 0.0001
            or abs(opening - op) > 0.0001
            or abs(raw - official) > official * 0.001
        ):
            return None
        if official == low < lo and abs(high - hi) <= 0.0001:
            key = "low_price"
        elif official == high > hi and abs(low - lo) <= 0.0001:
            key = "high_price"
        else:
            return None
        return {
            "field": key,
            "original": bar[key],
            "corrected": official,
            "quote_time": quote["quote_time"],
            "source": "NASDAQ_CLOSE_AND_YAHOO_SCREEN",
        }
    except (KeyError, ValueError, TypeError, OSError, OverflowError):
        return None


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
            or not at_close(stamp, session, now)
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
