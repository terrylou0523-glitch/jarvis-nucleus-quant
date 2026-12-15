"""Complete a pending close in a *staged* copy of the published Pages branch.

The full market scan, rank permissions, and previously complete P10 records are
immutable. No portfolio settings or credentials are read. Only run after the
close and before the next opening with the most recent public scan.
"""

from __future__ import annotations

import argparse
import hashlib
import math
import shutil
import sys
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.p10_market import acquire, positive, read_cache, write_cache
from app.p10_lookup import location, read_lookup
from app.p10_tracking import dates_through, publish, when
from app.pages_snapshot import write_snapshot


def evidence(root, observed):
    payload = read_cache(root / "jarvis-data.json.gz")
    market = payload["meta"]["full_market_audit"]
    day = payload["meta"]["as_of_date"]
    source = max((root / "history/scans").glob("*.json.gz"))
    last = read_cache(source)
    audit = last["audit"]
    close, _, opening = when(day)
    path = Path("history/p10") / (day + ".json.gz")
    record = read_cache(root / path)
    p10 = market.get("p10", {})
    if not close <= datetime.fromisoformat(last["captured_at"]) <= observed < opening:
        raise ValueError("Outside the same-close verification window")
    if (
        day != last["date"]
        or day != audit.get("quote_reference_session")
        or not audit.get("session_confirmed")
        or audit.get("intraday")
        or audit.get("quote_recovery")
        or not audit.get("decisions")
        or len(audit["decisions"]) != market.get("total_exchange_equities")
        or p10 != audit.get("p10")
        or p10.get("ready")
        or not record
        or record["signal"].get("ready")
        or record["day"] != day
        or record["version"] != p10["version"]
    ):
        raise ValueError("Requires the latest incomplete and confirmed market close")
    return payload, day, path, source, audit


def check_spy(rows, day, total):
    """The independent adjusted series must reproduce the benchmark return."""
    if (
        total.get("end") != day
        or total.get("start", "") >= day
        or not positive(total.get("factor"))
    ):
        raise ValueError("Missing SPY benchmark change")
    prices = {d: v[1] for d, v in rows.items() if d <= day and positive(v[1])}
    prior = max((d for d in prices if d < day), default=None)
    if (
        prior != total.get("start")
        or day not in prices
        or not math.isclose(prices[day] / prices[prior], total["factor"], rel_tol=1e-6)
    ):
        raise ValueError("SPY series disagrees with published return")
    return prices


def refresh(root, cache):
    from app.market_scanner import fetch_sec_exchange_universe

    if cache.resolve().is_relative_to(root.resolve()):
        raise ValueError("Store private quote inputs outside the published tree")
    payload, day, path, source, audit = evidence(root, datetime.now(UTC))
    ciks = fetch_sec_exchange_universe(live_network=True).get("ciks")
    if not ciks:
        raise ValueError("No current EDGAR directory")
    data, _ = acquire(None, ["SPY"], dates_through(day), {}, cache)
    audit["spy_prices"] = check_spy(data.get("SPY", {}), day, audit["spy_total"])
    held = dict.fromkeys(audit.get("quote_holds", ()), True)
    scan = {
        "as_of_date": day,
        "full_market_audit": audit,
        "ingestion": {"quote_holds": held},
    }
    # Roll back incomplete attempts. The timed public scan remains the original.
    with TemporaryDirectory(dir=root.parent) as temp:
        stage = Path(temp)
        dest = stage / path
        shutil.copytree((root / path).parent, dest.parent)
        signal = publish(stage, None, scan, ciks, cache=cache)
        if not signal.get("ready") or signal.get("issues"):
            raise ValueError(
                f"Incomplete P10 checks: {signal.get('issues')}, assessed {signal.get('assessed', 0)}"
            )
        entry = read_cache(dest)
        if entry.get("signal") != signal:
            raise ValueError("Signal and forward ledger differ")
        entry["repaired_from"] = {
            "scan": source.name,
            "scan_sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
            "original_observation": audit["p10"].get("observed"),
            "original_assessed": audit["p10"].get("assessed"),
            "original_issues": audit["p10"].get("issues"),
        }
        write_cache(dest, entry)
        payload["meta"]["full_market_audit"]["p10"] = signal
        if audit.get("risk_watch", {}).get("day") == day:
            payload["meta"]["full_market_audit"]["risk_watch"] = audit["risk_watch"]
        lookup = read_lookup(stage, signal)
        if lookup:
            payload["meta"]["full_market_audit"]["p10_lookup"] = lookup
        write_snapshot(stage, root, payload["meta"], payload["stocks"])
        if read_cache(stage / "jarvis-data.json.gz") != payload:
            raise ValueError("Public snapshot serialization mismatch")
        if evidence(root, datetime.now(UTC))[3] != source:
            raise ValueError("Newer market scan detected")
        if lookup:
            target = location(root, day)
            target.parent.mkdir(parents=True, exist_ok=True)
            location(stage, day).replace(target)
        for name in [
            path,
            "jarvis-charts.json.gz",
            "jarvis-data.json.gz",
            "jarvis-main.json.gz",
            "index.html",
        ]:
            (stage / name).replace(root / name)
    return signal


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-dir", required=True, type=Path)
    parser.add_argument("--cache", required=True, type=Path)
    args = parser.parse_args()
    result = refresh(args.out_dir, args.cache)
    print(result["day"], result["event"], result["assessed"], result["qualified"])
