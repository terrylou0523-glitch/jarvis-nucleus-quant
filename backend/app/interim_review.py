"""Revalidate existing supplemental statements after non-results SEC reports.

The review is specific to the issuer, original financials and exact event set.
It cannot import any new figure or grant permission to trade a supplement.
"""
import hashlib
import json
import re
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from app.screen_metadata import session_close

ROOT = Path(__file__).parent / "reference"
FILE = ROOT / "interim-review-20261228.json"
ET = ZoneInfo("America/New_York")


def digest(item):
    raw = json.dumps(item, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(raw.encode()).hexdigest()


def valid_receipt(receipt, observed):
    try:
        stamp = datetime.fromisoformat(receipt["observed"])
        return bool(stamp.tzinfo is not None and stamp < session_close(observed)
                    and stamp.astimezone(ET).date().isoformat() == observed
                    and re.fullmatch("[0-9a-f]{64}", receipt["sha256"]))
    except (ValueError, TypeError, KeyError):
        return False


def attach_review(results, session, path=FILE):
    """Attach evidence only when it matches the original pack and SEC snapshot."""
    if session < "2026-12-28" or not path.is_file():
        return
    packet = json.loads(path.read_text())
    observed, cutoff = packet["session"], packet["cutoff"]
    if not cutoff < observed <= session:
        return
    source = json.loads((ROOT / "filing-review-20261224.json").read_text())
    if source["session"] != cutoff:
        return
    for ticker, review in packet["records"].items():
        item = results.get(ticker)
        issuer = source["records"].get(ticker)
        if not item or not issuer or "rows" not in item:
            continue
        if not (item["cik"] == review["cik"] == issuer["cik"]
                and item["observed"] < cutoff
                and issuer["checked"] == cutoff
                and issuer["submissions_sha256"] == review["submissions_sha256"]
                and digest(item) == review["record_sha256"]):
            continue
        filings = review["filings"]
        stamps = [r["filed"] for r in filings]
        actual = [[day, form] for day, form in issuer["events"] if day >= item["observed"]]
        if (not stamps or actual != [[day, "6-K"] for day in stamps]
                or len({r["accession"] for r in filings}) != len(filings)
                or any(not re.fullmatch(r"\d{10}-\d\d-\d{6}", r["accession"])
                       or not r["subject"] for r in filings)):
            continue
        statements = review["statements"]
        if (set(statements) != {"income-statement", "balance-sheet", "cash-flow-statement"}
                or any(not item["end"] <= r["updated"] <= cutoff for r in statements.values())):
            continue
        receipts = [*filings, *statements.values()]
        if not all(valid_receipt(r, observed) for r in receipts):
            continue
        item["interim_review"] = dict(
            observed=observed, cutoff=cutoff, dates=stamps, digest=digest(review),
            accessions=[r["accession"] for r in filings],
            submissions_sha256=review["submissions_sha256"],
        )


def matches_review(item, issuer, session):
    proof = item["interim_review"]
    if not (proof["observed"] <= session and issuer.get("checked") == session
            and issuer.get("reports") and "events" in issuer
            and issuer.get("cik") and int(issuer["cik"]) == item["cik"]):
        return False
    # Newly posted filings, revisions, missing events or a newer reporting
    # period invalidate the review. A date alone cannot cover a second filing.
    accessions = issuer.get("event_accessions")
    if accessions is None:
        # Only a verified unchanged EDGAR index may carry the original
        # submissions receipt forward instead of a fresh accession list.
        if (not issuer.get("index_sha256") or
                issuer.get("submissions_sha256") != proof["submissions_sha256"]):
            return False
    else:
        if len(accessions) != len(issuer["events"]):
            return False
        known = [acc for (day, _), acc in zip(issuer["events"], accessions)
                 if item["observed"] <= day <= session]
        if known != proof["accessions"]:
            return False
    events = [[day, form] for day, form in issuer["events"]
              if item["observed"] <= day <= session]
    return (events == [[day, "6-K"] for day in proof["dates"]]
            and not any(end > item["end"] or filed >= item["observed"]
                        for end, filed, _ in issuer["reports"] if filed <= session))
