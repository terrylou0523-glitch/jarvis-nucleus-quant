"""Reuse only verified closes for the target session. Older bars are incremental inputs only."""

from dataclasses import asdict
from datetime import date, timedelta
import re
import gzip
import hashlib
import json
from pathlib import Path
from zoneinfo import ZoneInfo

from app.providers.base import ProviderFetchResult
from app.scan_clock import last_close


class MarketInputCache:
    def __init__(self, root, observed_at, session=None):
        eastern = observed_at.astimezone(ZoneInfo("America/New_York"))
        phase = "after-close" if last_close(eastern) == eastern.date().isoformat() else "before-close"
        self.root = Path(root) / f"{eastern.date()}-{phase}" if root else None

        self.prior = []
        if not self.root or not session:
            return
        target = date.fromisoformat(session)
        if target > eastern.date():
            raise ValueError("Future trading session")
        # Retries after NY midnight still belong to the same completed session.
        self.root = Path(root) / f"{session}-after-close"
        for directory in sorted(
            Path(root).glob("????-??-??-after-close"), reverse=True
        ):
            if not directory.is_dir() or directory.is_symlink():
                continue
            if directory.name[:10] < (target - timedelta(days=8)).isoformat():
                for file in directory.glob("*.json.gz"):
                    if re.fullmatch(r"[0-9a-f]{64}\.json\.gz", file.name):
                        file.unlink()
            elif directory.name[:10] < session:
                self.prior.append(directory)

    def previous(self, ticker):
        for folder in self.prior:
            saved = self.load(ticker, folder.name[:10], folder)
            if saved and saved[0].source == "yfinance":
                return saved[0]
        return None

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

    def load(self, ticker, expected_day, directory=None):
        if self.root is None or not expected_day:
            return None
        path = (directory or self.root) / self.path(ticker).name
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
        except (ValueError, KeyError, IndexError, OSError, EOFError, TypeError):
            return None


def current_statement(result, session, latest):
    """Match the scorer's latest available period. A price hit need not be a PIT hit."""
    eligible = [r for r in result.financials_pit if r.get("available_date")
                and r["available_date"] <= session and r.get("period_end_date")]
    if not eligible:
        return None
    row = max(eligible, key=lambda r: (r["period_end_date"], r.get("period_type") == "TTM",
                                       r["available_date"]))
    end = date.fromisoformat(row["period_end_date"])
    filed = row.get("filing_date")
    if (not filed or not row["period_end_date"] <= filed <= row["available_date"]
            or (date.fromisoformat(session) - end).days > 195
            or (latest and (date.fromisoformat(latest) - end).days > 7)):
        return None
    return row


def verified_replacement(old, new, session, latest):
    """Do not lose the current close or move to an older statement on a failed retry."""
    if (new.ticker != old.ticker or not new.success or not new.daily_bars
            or new.daily_bars[-1].get("trade_date") != session
            or (old.security or {}).get("currency") != (new.security or {}).get("currency")):
        return False
    prior = max((r["period_end_date"] for r in old.financials_pit
                 if r.get("available_date") and r["available_date"] <= session), default="")
    row = current_statement(new, session, latest)
    return bool(row and row["period_end_date"] >= prior)
