"""Keep one verified SEC registry through same-session runner restarts.

Only public issuer identifiers, reporting dates and the quarterly source receipts
are retained. Quotes, rankings, portfolio state and credentials never enter it.
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import date, datetime, timedelta

from app.p10 import CAP_LIMIT
from app.p10_market import (
    ET,
    filing_quarters,
    issuer_inputs,
    read_cache,
    write_cache,
)


def _digest(data):
    raw = json.dumps(data, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(raw.encode()).hexdigest()


def _complete(day, ids, dates, registry):
    start = (date.fromisoformat(day) - timedelta(days=185)).isoformat()
    quarters = list(filing_quarters(day))
    if (
        not isinstance(registry, list)
        or len(registry) != len(quarters)
        or not isinstance(ids, dict)
        or not isinstance(dates, dict)
        or min(len(ids), len(dates)) < CAP_LIMIT
    ):
        return False
    for row, (yr, q, end) in zip(registry, quarters):
        stamp = date.fromisoformat(row["checked"])
        if (
            row["quarter"] != f"{yr}Q{q}"
            or row["current"] is not True
            or not re.fullmatch("[a-f0-9]{64}", row["sha256"])
            or stamp.isoformat() > day
            or (stamp.isoformat() != day and stamp < end + timedelta(days=2))
        ):
            return False
    if any(
        not re.fullmatch(r"[A-Z0-9.-]{1,14}", symbol)
        or not re.fullmatch(r"[1-9][0-9]{0,9}", str(cik))
        for symbol, cik in ids.items()
    ):
        return False
    return (
        all(
            re.fullmatch(r"[1-9][0-9]{0,9}", cik)
            and start <= date.fromisoformat(stamp).isoformat() == stamp < day
            for cik, stamp in dates.items()
        )
        and len(set(map(str, ids.values())).intersection(dates)) >= CAP_LIMIT
    )


def _load(path, day, now, close):
    try:
        data = read_cache(path)
        if not isinstance(data, dict) or not data:
            return {}
        checksum = data.pop("sha256")
        if checksum != _digest(data):
            return {}
        session = data["day"]
        observed = datetime.fromisoformat(data["observed"])
        if (
            observed.tzinfo is None
            or observed > now
            or observed.astimezone(ET).date().isoformat() != session
            or (session == day and observed < close)
            or not 0
            <= (date.fromisoformat(day) - date.fromisoformat(session)).days
            <= 30
            or not _complete(session, data["issuers"], data["dates"], data["records"])
        ):
            return {}
        return dict(data, sha256=checksum)
    except (ValueError, KeyError, OverflowError, TypeError):
        return {}


def resolve(root, day, now, close, ciks, dates, registry):
    """Return screening inputs, verified identities for the paper ledger and provenance."""
    path = root / "issuers" / "latest.json.gz"
    try:
        available = _complete(day, ciks, dates, registry)
    except (ValueError, KeyError, OverflowError, TypeError):
        available = False
    if available:
        # A full live refresh takes precedence over every stored receipt.
        if now >= close and now.astimezone(ET).date().isoformat() == day:
            data = {
                "day": day,
                "observed": now.isoformat(),
                "issuers": ciks,
                "dates": dates,
                "records": registry,
            }
            data["sha256"] = _digest(data)
            try:
                write_cache(path, data)
            except OSError:
                # A write failure cannot invalidate an otherwise valid live scan.
                pass
        return ciks, dates, registry, ciks, {}
    archived = _load(path, day, now, close)
    if archived and archived["day"] == day:
        saved = {r["quarter"]: r["sha256"] for r in archived["records"]}
        # A positive revision in a partially recovered source must be reviewed.
        conflict = any(
            r.get("current") and saved.get(r.get("quarter")) != r.get("sha256")
            for r in registry
        )
        if not conflict:
            ids = ciks or archived["issuers"]
            return (
                ids,
                archived["dates"],
                archived["records"],
                ids,
                {
                    "issuer_session": day,
                    "issuer_observed": archived["observed"],
                    "issuer_sha256": archived["sha256"],
                },
            )
    # Older or conflicting reference material is only a preview. 'issuer_inputs'
    # adds a non-current marker, and no fallback identities reach the ledger.
    kwargs = {"ref": path} if archived else {}
    ids, recent, records = issuer_inputs(
        day, ciks, dates, registry, preview_only=True, **kwargs
    )
    return ids, recent, records, ciks, {}
