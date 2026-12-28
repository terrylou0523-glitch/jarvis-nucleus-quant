"""Session-bound fallback quotes and read-only valuation of old half-day gaps."""

import gzip
import json
import re
from datetime import UTC, datetime
from functools import lru_cache

from app.scan_clock import parse
from app.screen_metadata import ET, at_close, number, session_close


def screen_bar(row, day, captured, held=False):
    """Require a regular-session close already known when this scan completed."""
    if not captured or held or row.get("currency") != "USD" or row.get("quote_hold"):
        return None
    price, prior, stamp = (row.get(k) for k in ("price", "prev_close", "quote_time"))
    if not all(number(x) and x > 0 for x in (price, prior, stamp)):
        return None
    try:
        if not at_close(datetime.fromtimestamp(stamp, UTC), day, captured):
            return None
    except (TypeError, ValueError, OverflowError, OSError):
        return None
    op, low, high = (row.get(k) for k in ("open", "low", "high"))
    if not all(number(x) and x > 0 for x in (op, low)):
        return None
    if low > min(op, price) or (high is not None and (not number(high) or high < max(op, price))):
        return None
    return dict(close=price, open=op, low=low, hold=abs(price / prior - 1) > 0.25)


def archive_marks(out, evidence):
    """Resolve only missing valuations from the *original* half-day observation.

    Never substitute the newest scan, return tradable opens/lows or touch the
    original observations. Keep only the needed close prints in the public audit.
    """
    @lru_cache(maxsize=8)
    def original(day, captured_at, archive):
        if not isinstance(archive, str) or not re.fullmatch(
            r"history/scans/\d{4}-\d\d-\d\dT\d{6}Z\.json\.gz", archive
        ):
            return {}
        try:
            close = session_close(day).astimezone(ET)
            captured = parse(captured_at)
            if close.hour >= 16 or not captured or captured < close:
                return {}
            with gzip.open(out / archive, "rt") as stream:
                source = json.load(stream)
            audit = source["audit"]
            if (
                source["date"] != day or source["captured_at"] != captured_at
                or audit["archive_url"] != archive or audit["quote_reference_session"] != day
                or audit["session_confirmed"] is not True or audit.get("intraday")
                or audit.get("quote_recovery") or audit.get("close_source")
            ):
                return {}
            marks = {}
            for symbol, row in audit["decisions"].items():
                if symbol in source.get("scores", {}) or symbol in audit.get("quote_holds", ()):
                    continue
                bar = screen_bar(row, day, captured)
                if bar and not bar["hold"] and row.get("high") is not None:
                    marks[symbol] = dict(close=bar["close"], quote_time=row["quote_time"])
            return marks
        except (OSError, EOFError, ValueError, KeyError, TypeError, AttributeError):
            return {}

    def lookup(observation, symbol):
        if symbol in observation["bars"]:
            return None
        day, stamp, archive = (observation.get(k) for k in ("date", "captured_at", "archive"))
        mark = original(day, stamp, archive).get(symbol)
        if mark:
            proof = evidence.setdefault(day, dict(archive=archive, captured_at=stamp, marks={}))
            proof["marks"][symbol] = mark
            return mark["close"]

    return lookup
