"""Same-session fallback for verified inputs when the live provider rate-limits a retry."""

from dataclasses import asdict
import gzip
import hashlib
import json
from pathlib import Path
from zoneinfo import ZoneInfo

from app.providers.base import ProviderFetchResult


class MarketInputCache:
    def __init__(self, root, observed_at):
        eastern = observed_at.astimezone(ZoneInfo("America/New_York"))
        phase = "after-close" if eastern.hour >= 16 else "before-close"
        self.root = Path(root) / f"{eastern.date()}-{phase}" if root else None

    def path(self, ticker):
        return self.root / (hashlib.sha256(ticker.encode()).hexdigest() + ".json.gz")

    def save(self, result, captured_at):
        if self.root is None:
            return
        self.root.mkdir(parents=True, exist_ok=True)
        path = self.path(result.ticker)
        pending = path.with_suffix(".tmp")
        with gzip.open(pending, "wt") as out:
            json.dump(
                {"captured_at": captured_at.isoformat(), "input": asdict(result)},
                out,
                separators=(",", ":"),
                allow_nan=False,
            )
        pending.replace(path)

    def load(self, ticker, expected_day):
        if self.root is None or not expected_day:
            return None
        path = self.path(ticker)
        if not path.is_file():
            return None
        try:
            with gzip.open(path, "rt") as stream:
                saved = json.load(stream)
            result = ProviderFetchResult(**saved["input"])
            if (
                result.ticker != ticker
                or not result.success
                or not result.financials_pit
                or result.daily_bars[-1]["trade_date"] != expected_day
            ):
                return None
            return result, saved["captured_at"]
        except (ValueError, KeyError, IndexError, OSError, TypeError):
            return None
