"""Dated evidence of filing dates. No estimates, scores or statement values."""

from datetime import UTC, date, datetime
import hashlib
import json
from pathlib import Path
import re

SEED = Path(__file__).parent / "reference/filing-review-20261224.json"
PERIODIC = {"10-Q", "10-K", "20-F", "40-F"}
EVENTS = {"6-K", "6-K/A", "10-Q/A", "10-K/A", "20-F/A", "40-F/A"}


def capture(ticker, cik, raw, observed, session):
    """Preserve identity, observation time and exact bytes' digest for audit."""
    payload = json.loads(raw)
    if int(payload["cik"]) != int(cik) or ticker not in payload["tickers"]:
        raise ValueError("SEC issuer mismatch")
    if observed.tzinfo is None or observed.astimezone(UTC).date() <= date.fromisoformat(session):
        raise ValueError("Only completed sessions may be archived")
    recent = payload["filings"]["recent"]
    reports, events = [], []
    for end, filed, form in zip(recent["reportDate"], recent["filingDate"], recent["form"], strict=True):
        date.fromisoformat(filed)
        if filed > session:
            continue
        if form in EVENTS:
            events.append([filed, form])
        if form in PERIODIC and end:
            if date.fromisoformat(end) > date.fromisoformat(filed):
                raise ValueError("Future reporting period")
            reports.append([end, filed, form])
    if not reports:
        raise ValueError("No periodic report")
    return dict(cik=int(cik), checked=session, reports=reports[:25], events=events[:16],
                observed_utc=observed.astimezone(UTC).isoformat(),
                submissions_sha256=hashlib.sha256(raw).hexdigest())


def merge_snapshot(data, tickers, ciks, day, path=SEED, now=None):
    """Only advance to the reviewed date. Later scans must still refresh."""
    if day < "2026-12-24" or not path.exists():
        return
    packet = json.loads(path.read_text())
    session = packet["session"]
    now = now or datetime.now(UTC)
    if session > day:
        return
    for ticker in tickers:
        row = packet["records"].get(ticker)
        previous = data.get(ticker, {})
        if not row or previous.get("checked", "") >= session:
            continue
        known = ciks.get(ticker) or previous.get("cik")
        if not known or int(known) != row["cik"]:
            continue
        stamp = datetime.fromisoformat(row["observed_utc"])
        if (stamp.tzinfo is None or stamp > now or stamp.date().isoformat() <= session
                or row.get("checked") != session or not row.get("reports")
                or not re.fullmatch("[0-9a-f]{64}", row.get("submissions_sha256", ""))
                or any(not (end <= filed <= session and form in PERIODIC)
                       for end, filed, form in row["reports"])
                or any(filed > session or form not in EVENTS for filed, form in row["events"])):
            continue
        # A truncated record cannot roll back evidence we already hold.
        if (max((r[0] for r in previous.get("reports", [])), default="") >
                max(r[0] for r in row["reports"])):
            continue
        data[ticker] = row
