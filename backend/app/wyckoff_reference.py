"""Optional derived evidence for a completed session with older close-only caches.

Only an unaltered full-directory quote for the same listing and day can use
the reference. A conflict, stale report or malformed bar is never overwritten.
"""

from __future__ import annotations

import gzip
import hashlib
import json
from datetime import date
from pathlib import Path

from app.p10_market import valid_quote
from app.wyckoff import VERSION, WINDOW

ROOT = Path(__file__).parent / "reference"


def digest(value):
    raw = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def identity(symbol, rec):
    keys = (
        "listing",
        "in_directory",
        "currency",
        "price",
        "quote_time",
        "prev_close",
        "open",
        "low",
    )
    return digest([symbol, *[rec[k] for k in keys]])


def read(days):
    """There is no nearest-date lookup and no implicit carry to the next day."""
    try:
        tag = date.fromisoformat(days[-1]).strftime("%Y%m%d")
        path = ROOT / f"wyckoff-{tag}.json.gz"
        if not path.is_file() or len(days) != WINDOW:
            return {}
        with gzip.open(path, "rt", encoding="utf-8") as stream:
            doc = json.load(stream)
        if (
            doc["version"] == VERSION
            and doc["day"] == days[-1]
            and doc["calendar"] == digest(list(days))
            and isinstance(doc["rows"], dict)
            and doc["checksum"] == digest(doc["rows"])
        ):
            return doc["rows"]
    except (
        OSError,
        EOFError,
        TypeError,
        ValueError,
        KeyError,
        IndexError,
        ArithmeticError,
    ):
        pass
    return {}


def match(rows, symbol, rec, day, benchmark):
    if symbol not in rows:
        return None
    from app.p10_tracking import when

    try:
        entry = rows[symbol]
        if (
            not valid_quote(rec, day)
            or not rec.get("in_directory")
            or not rec.get("listing")
            or rec["quote_time"] < when(day)[0].timestamp()
            or entry["identity"] != identity(symbol, rec)
        ):
            return None
        x = entry["observation"]
        if (
            not isinstance(x, dict)
            or "error" in x
            or x["phase"] not in {"A", "B", "C", "D", "E", "X", "-"}
            or abs(rec["price"] - x["close"]) > 0.0051
            or not 0 < x["lo20"] <= x["close"] <= x["hi20"]
            or not x["rv"] >= 0
            or not x["spread"] >= 0
        ):
            return None
        return dict(
            x,
            daily_reference=True,
            rel20=(
                round(entry["return20"] - benchmark, 2)
                if benchmark is not None
                else None
            ),
        )
    except (KeyError, TypeError, ValueError, ArithmeticError):
        return None
