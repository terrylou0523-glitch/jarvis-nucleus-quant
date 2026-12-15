"""Recheck malformed cached research candles without changing the scan's prices.

This runs after other market work. There are no retries for uncached names,
short histories, missing quote panels, split conflicts, or failed quote checks.
Only a whole re-observed series may replace the research input.
"""

from __future__ import annotations

import hashlib
import time
from collections import Counter
from datetime import date, timedelta
from pathlib import Path

from app.data_services import limited
from app.p10_market import SYMBOL, positive, read_cache, write_cache
from app.wyckoff import WINDOW

# Internal work ceilings. These are not provider quota claims.
MAX_PER_CLOSE = 120
MAX_SECONDS = 90
MIN_SPACING = 0.40


def download(ticker, days):
    import yfinance as yf

    from app.wyckoff_watch import capture

    end = date.fromisoformat(days[-1]) + timedelta(days=1)
    return capture(
        yf.Ticker(ticker).history(
            start=days[0],
            end=end.isoformat(),
            auto_adjust=False,
            actions=False,
            prepost=False,
            interval="1d",
            timeout=6,
            raise_errors=True,
        )
    )


def agrees(old, new, days):
    """Require the same session, same current price, and the same price basis."""
    if len(new) != WINDOW or len(old) != WINDOW:
        return False
    for i, (a, b) in enumerate(zip(old, new)):
        if len(b) != 7 or a[0] != days[i] or b[0] != a[0] or not positive(b[4]):
            return False
        if not positive(a[4]) or abs(a[4] - b[4]) > max(0.005, 0.002 * a[4]):
            return False
    return abs(old[-1][4] - new[-1][4]) <= 0.00501


def token(name):
    return (
        hashlib.sha256(("wyckoff-recheck-1/" + name).encode()).hexdigest() + ".json.gz"
    )


class Recheck:
    """Share the existing private session cache and Yahoo throttle signal."""

    def __init__(self, root, days, audit, ingest, fetch=None):
        self.days = days
        self.day = days[-1]
        self.next_at = 0
        self.deadline = time.monotonic() + MAX_SECONDS
        self.fetch = fetch or download
        self.stats = Counter()
        self.service = (
            (ingest.get("service_report") or {}).get("services", {}).get("Yahoo", {})
        )
        self.cached = ingest.get("cached_inputs") or {}
        self.sources = ingest.get("sources") or {}
        self.other = ingest.get("wyckoff_extra") or {}
        self.root = Path(root) / (self.day + "-after-close") if root else None
        self.budget = self.root / token("budget/") if self.root else None
        saved = read_cache(self.budget)
        count = saved.get("used") if isinstance(saved, dict) else None
        self.used = (
            count
            if type(count) is int and 0 <= count <= MAX_PER_CLOSE
            else (MAX_PER_CLOSE if self.budget and self.budget.is_file() else 0)
        )
        self.blocked = bool(
            audit.get("intraday")
            or (audit.get("quote_repair") or {}).get("limited")
            or self.service.get("limited")
            or not self.service.get("enabled")
            or not root
        )

    def candidate(self, ticker, old):
        # Prefer candles already captured by the separate paper scan, if any.
        if ticker in self.other and agrees(old, self.other[ticker], self.days):
            self.stats["reused"] += 1
            return self.other[ticker]
        if (
            not self.root
            or not SYMBOL.fullmatch(ticker)
            or ticker not in self.cached
            or self.sources.get(ticker) != "yfinance"
        ):
            return None
        path = self.root / token(ticker)
        cached = read_cache(path)
        if (
            isinstance(cached, dict)
            and cached.get("ticker") == ticker
            and cached.get("day") == self.day
        ):
            self.stats["cached"] += 1
            return cached.get("bars")
        if (
            self.blocked
            or self.used >= MAX_PER_CLOSE
            or time.monotonic() >= self.deadline
        ):
            self.stats["deferred"] += 1
            return None
        cap = self.service.get("cap")
        if cap and self.service.get("used", 0) >= cap:
            self.stats["deferred"] += 1
            return None
        if self.next_at > time.monotonic():
            time.sleep(max(0, self.next_at - time.monotonic()))
        if time.monotonic() >= self.deadline:
            self.stats["deferred"] += 1
            return None
        self.used += 1
        write_cache(self.budget, {"used": self.used})
        self.next_at = time.monotonic() + MIN_SPACING
        self.service["used"] = self.service.get("used", 0) + 1
        self.stats["requests"] += 1
        try:
            fresh = self.fetch(ticker, self.days)
        except Exception as exc:  # noqa: BLE001 - the provider raises several private exception types.
            throttle = (
                limited(type(exc).__name__)
                or limited(exc)
                or getattr(exc, "code", None) == 429
                or getattr(getattr(exc, "response", None), "status_code", None) == 429
            )
            if throttle:
                self.stats["limited"] += 1
                self.service["limited"] = self.service.get("limited", 0) + 1
                self.blocked = True
            else:
                self.stats["failed"] += 1
                self.service["failed"] = self.service.get("failed", 0) + 1
                if self.stats["failed"] >= 3:
                    self.blocked = True
            return None
        key = "ok" if fresh else "failed"
        self.service[key] = self.service.get(key, 0) + 1
        if not fresh:
            self.stats["failed"] += 1
            if self.stats["failed"] >= 3:
                self.blocked = True
        write_cache(path, {"ticker": ticker, "day": self.day, "bars": fresh})
        return fresh

    def try_panel(self, ticker, rows):
        try:
            fresh = self.candidate(ticker, rows)
            if fresh and agrees(rows, fresh, self.days):
                return fresh
            if fresh:
                self.stats["conflict"] += 1
        except (OSError, TypeError, KeyError, ValueError, IndexError, ArithmeticError):
            self.stats["failed"] += 1
            self.blocked = True
        return None
