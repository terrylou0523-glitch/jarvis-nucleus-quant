"""Repair a misaligned ETF return interval without changing any portfolio signal."""

import gzip
import hashlib
import json
import math
from pathlib import Path
import re

from app.p10_tracking import when
from app.scan_clock import parse
from app.screen_metadata import number


def _verified(out, prev, obs, receipt, *, legacy=False):
    """A later scan must cover exactly one session and precede the next open."""
    day = obs["date"]
    try:
        close, _, opening = when(day)
        captured = parse(receipt["captured_at"])
        source = receipt["archive"]
        if (
            receipt["original"] != obs["archive"] or source == obs["archive"]
            or not re.fullmatch(r"history/scans/\d{4}-\d\d-\d\dT\d{6}Z\.json\.gz", source)
            or not close <= parse(obs["captured_at"]) < captured < opening
            or when(prev)[1] != day or not obs.get("regime_verified")
        ):
            return None
        raw = (out / source).read_bytes()
        data = json.loads(gzip.decompress(raw))
        audit = data["audit"]
        if legacy:
            # Older scan archives omitted the three ETF legs. Use the exact
            # pre-open release extract, pinned to its companion scan bytes.
            if hashlib.sha256(raw).hexdigest() != receipt["archive_sha256"]:
                return None
            factors = receipt["etf_factors"]
        else:
            factors = audit["confirmed_etf_factors"]
        spy = audit["spy_total"]
        frozen, updated = obs["market_signal"], audit["market_signal"]
        if (
            data["date"] != day or data["captured_at"] != receipt["captured_at"]
            or audit["archive_url"] != source or audit["quote_reference_session"] != day
            or audit["session_confirmed"] is not True or audit.get("intraday")
            or audit.get("quote_recovery") or audit.get("close_source")
            or any(frozen[k] != updated[k] for k in ("day", "rule", "side", "target", "close"))
            or frozen["day"] != day or not frozen["target"]
            or factors["previous"] != prev or spy["start"] != prev or spy["end"] != day
            or not all(len(factors[key]) == 3 and all(number(v) and v > 0 for v in factors[key])
                       for key in ("overnight", "intraday"))
            or not math.isclose(factors["overnight"][0] * factors["intraday"][0],
                                spy["factor"], rel_tol=1e-10)
        ):
            return None
        return dict(obs, etf_factors=factors, spy_total=spy)
    except (OSError, EOFError, ValueError, KeyError, TypeError, AttributeError):
        return None


def aligned_history(out, history, scan):
    """Use a separate reporting view. Never overwrite frozen dates or candidates."""
    audit = scan["full_market_audit"]
    evidence = audit["etf_repairs"] = {}
    refs = json.loads(Path(__file__).with_name("reference").joinpath("etf-receipts.json").read_text())
    result = list(history)
    for idx, obs in enumerate(history[1:], 1):
        prev, day = history[idx - 1]["date"], obs["date"]
        if (obs.get("version", 2) < 4 or not obs.get("archive")
                or (obs.get("etf_factors") or {}).get("previous") == prev):
            continue
        path = out / "history" / "etf-receipts" / (day + ".json")
        receipt = refs.get(day)
        if day not in refs:
            if path.is_file():
                receipt = json.loads(path.read_text())
            elif day == scan["as_of_date"] and audit.get("confirmed_etf_factors"):
                receipt = dict(original=obs["archive"], archive=audit["archive_url"],
                               captured_at=scan["completed_at"])
        if not receipt:
            continue
        fixed = _verified(out, prev, obs, receipt, legacy=day in refs)
        if fixed:
            result[idx] = fixed
            evidence[day] = receipt
            if day not in refs and not path.exists():
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(json.dumps(receipt))
    return result
