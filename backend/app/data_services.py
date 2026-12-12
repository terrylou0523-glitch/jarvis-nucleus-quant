"""Per-run service telemetry and conservative UTC budgets shared by published retries."""

import json
import math
import os
import threading
from collections import Counter
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
import httpx

KEYS = {
    "FMP": "FMP_API_KEY",
    "Twelve Data": "TWELVE_DATA_API_KEY",
    "Alpha Vantage": "ALPHA_VANTAGE_API_KEY",
    "Finnhub": "FINNHUB_API_KEY",
}
# Internal ceilings, not claims about a vendor's plan.
CAPS = {
    "SEC XBRL": 400,
    "FMP": 100,
    "Twelve Data": 8,
    "Alpha Vantage": 10,
    "Finnhub": 30,
}


def limited(message):
    return any(
        x in str(message).lower()
        for x in ("rate limit", "ratelimit", "too many requests", "429", "rate_limit")
    )


class Services:
    def __init__(self, root, now):
        self.day = now.astimezone(timezone.utc).date().isoformat()
        self.lock = threading.Lock()
        self.blocked = set()
        path = root / "providers.json" if root else None
        prev = json.loads(path.read_text()) if path and path.exists() else {}
        old = prev.get("services", {}) if prev.get("utc_day") == self.day else {}
        self.rows = {
            k: dict(
                enabled=k not in KEYS or bool(os.getenv(KEYS[k])),
                cap=CAPS.get(k),
                used=old.get(k, {}).get("used", 0),
                ok=0,
                failed=0,
                limited=0,
            )
            for k in ["Yahoo", "Nasdaq", "SEC XBRL", *KEYS]
        }
        self.stats = Counter()

    def reserve(self, k, n=1):
        with self.lock:
            row = self.rows[k]
            if (
                not row["enabled"]
                or k in self.blocked
                or (row["cap"] and row["used"] + n > row["cap"])
            ):
                return False
            row["used"] += n
            return True

    def record(self, k, ok, throttle=False):
        with self.lock:
            row = self.rows[k]
            row["limited" if throttle else "ok" if ok else "failed"] += 1
            if k != "Yahoo" and (throttle or (row["failed"] >= 3 and not row["ok"])):
                self.blocked.add(k)

    def summary(self):
        return dict(utc_day=self.day, services=self.rows, stats=dict(self.stats))

    def alternate_close(self, ticker, session):
        """Restrict backup quotes to the requested US regular session."""
        for k, url, args in [
            (
                "Twelve Data",
                "https://api.twelvedata.com/time_series",
                dict(
                    interval="1day", start_date=session, end_date=session, adjust="none"
                ),
            ),
            (
                "Alpha Vantage",
                "https://www.alphavantage.co/query",
                dict(function="TIME_SERIES_DAILY"),
            ),
            ("Finnhub", "https://finnhub.io/api/v1/quote", {}),
        ]:
            if not self.reserve(k):
                continue
            try:
                args["token" if k == "Finnhub" else "apikey"] = os.getenv(KEYS[k])
                response = httpx.get(url, params=dict(symbol=ticker, **args), timeout=6)
                response.raise_for_status()
                data = response.json()
                if (
                    data.get("code") == 429
                    or data.get("Note")
                    or limited(data.get("Information"))
                ):
                    self.record(k, False, True)
                    continue
                if k == "Twelve Data":
                    meta = data["meta"]
                    row = data["values"][0]
                    if (
                        meta["currency"] != "USD"
                        or meta["symbol"] != ticker
                        or row["datetime"] != session
                    ):
                        raise ValueError
                    price = row["close"]
                elif k == "Alpha Vantage":
                    if data["Meta Data"]["2. Symbol"] != ticker:
                        raise ValueError
                    price = data["Time Series (Daily)"][session]["4. close"]
                else:
                    stamp = datetime.fromtimestamp(
                        data["t"], ZoneInfo("America/New_York")
                    )
                    if (
                        stamp.date().isoformat() != session
                        or stamp.hour != 16
                        or stamp.minute > 5
                    ):
                        raise ValueError
                    price = data["c"]
                value = float(price)
                if not math.isfinite(value) or value <= 0:
                    raise ValueError
                self.record(k, True)
                return value, k
            except (
                httpx.HTTPError,
                KeyError,
                IndexError,
                ValueError,
                TypeError,
                AttributeError,
                OverflowError,
                OSError,
            ) as exc:
                self.record(
                    k,
                    False,
                    getattr(getattr(exc, "response", None), "status_code", 0) == 429,
                )
        return None, None


def collect_batches(symbols, workers, fetch, accept, services):
    """Stop issuing work on a cluster of 429s. Keep unstarted symbols in queue order."""
    from concurrent.futures import ThreadPoolExecutor

    with ThreadPoolExecutor(max_workers=workers) as pool:
        for start in range(0, len(symbols), workers):
            batch = symbols[start : start + workers]
            throttled = 0
            for res, hit in pool.map(fetch, batch):
                throttled += hit
                accept(res)
            if throttled and throttled * 2 >= len(batch):
                rest = symbols[start + len(batch) :]
                services.stats["deferred"] += len(rest)
                return rest
    return []
