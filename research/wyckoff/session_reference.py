"""Prepare an optional exact-session reference from the two research input files.

The web worker never opens a remote database. Only derived indicators for missing
histories are exported. Daily candles, API keys and account data are not copied.
Use a trusted local copy of the pinned research data in the backend environment.
"""

import argparse
import csv
import gzip
import hashlib
import json
import sqlite3
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))
from app.p10_market import SYMBOL, positive, valid_quote
from app.p10_tracking import dates_through, when
from app.wyckoff import VERSION, WINDOW
from app.wyckoff_reference import digest, identity
from app.wyckoff_watch import analyse


def load(path):
    return json.loads(gzip.decompress(path.read_bytes()))


def stock(t, rec, db, days, archive, changes):
    day = days[-1]
    if (
        not SYMBOL.fullmatch(t)
        or not rec.get("in_directory")
        or not rec.get("listing")
        or not valid_quote(rec, day)
        or rec["quote_time"] < when(day)[0].timestamp()
    ):
        return "QUOTE", None
    if t in changes:
        return "ACTION", None
    path = archive / (t + ".csv.gz")
    if not path.exists():
        return "NO_REFERENCE", None
    with gzip.open(path, "rt") as stream:
        old = [x for x in csv.DictReader(stream) if days[0] <= x["date"] < day]
    if [x["date"] for x in old] != days[:-1]:
        return "GAP", None
    records = list(
        db.execute(
            """SELECT Date, Open, High, Low, Close, Volume FROM daily_prices
        WHERE Ticker IN (?,?) AND Date>=? AND Date<=? ORDER BY Date""",
            (t, t.replace("-", "."), days[0], day),
        )
    )
    if [x[0] for x in records] != days or not all(
        positive(x) for row in records for x in row[1:]
    ):
        return "BARS", None
    if abs(rec["price"] - records[-1][4]) > 0.00501:
        return "LAST", None
    if (
        not positive(rec.get("prev_close"))
        or abs(rec["prev_close"] / float(old[-1]["close"]) - 1) > 0.005
    ):
        return "PREVIOUS", None
    if any(
        not positive(rec.get(k)) or abs(rec[k] / records[-1][index] - 1) > 0.005
        for k, index in (("open", 1), ("low", 3))
    ):
        return "INTRADAY", None
    bars = []
    for idx, (daykey, o, h, low, p, v) in enumerate(records):
        adj = p
        if daykey != day:
            x = old[idx]
            adj, op, vol = [float(x[k]) for k in ("adj_close", "adj_open", "volume")]
            if not all(positive(n) for n in (adj, op, vol)):
                return "MISSING", None
            factor = adj / p
            if (
                not 0.5 <= factor <= 1.5
                or abs(o * factor / op - 1) > 0.005
                or abs(v / vol - 1) > 0.1
            ):
                return "CONFLICT", None
        bars.append([daykey, o, h, low, p, v, adj])
    x, _ = analyse(bars, days)
    if x.get("error"):
        return x["error"], None
    return "OK", {
        "identity": identity(t, rec),
        "observation": x,
        "return20": 100 * (bars[-1][6] / bars[-21][6] - 1),
    }


def signature(x):
    return x["phase"], [(e[0], e[1]) for e in x.get("events", [])]


def generate(archive, snapshot, dbfile, ya, dest):
    audit = load(archive)["audit"]
    snap = load(snapshot)
    day = snap["meta"]["as_of_date"]
    live = snap["meta"]["full_market_audit"]
    if (
        not audit.get("session_confirmed")
        or audit.get("quote_recovery")
        or audit.get("intraday")
        or not live["wyckoff"]["ready"]
        or day != audit["quote_reference_session"]
        or live["archive_url"] != audit["archive_url"]
        or live["wyckoff"]["day"] != day
    ):
        raise ValueError("Requires the matching verified closing archive")
    db = sqlite3.connect(dbfile.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)
    db.execute("PRAGMA trusted_schema=OFF")
    days = dates_through(day)[-WINDOW:]
    data = audit["decisions"]
    assert len(data) == audit["total_exchange_equities"] and day == days[-1]
    present = {
        t.replace(".", "-")
        for (t,) in db.execute("SELECT Ticker FROM daily_prices WHERE Date=?", (day,))
    }
    changes = {
        t.replace(".", "-")
        for (t,) in db.execute(
            """SELECT Ticker FROM corporate_actions
                   WHERE Date=? AND (Dividends>0 OR StockSplits>0)""",
            (day,),
        )
    }
    checks = Counter()
    rows = {}
    matched = 0
    for ticker in sorted(present & data.keys()):
        rec = data[ticker]
        reason, item = stock(ticker, rec, db, days, ya, changes)
        checks[reason] += 1
        if item is None:
            continue
        report = snap["stocks"].get(ticker, {}).get("wyckoff")
        if report and "phase" in report:
            if signature(report) != signature(item["observation"]):
                raise ValueError(f"Overlapping signals disagree for {ticker}")
            matched += 1
        if ticker in snap["stocks"]:
            continue
        # A new verified close can contain corrections to a previous low.
        # Rebuild from both source panels above, including all prior supplements.
        # Never relax the identity check or copy a previous result into the file.
        prior = live["wyckoff"]["extra"].get(ticker)
        if prior and prior.get("daily_reference") is True:
            if signature(prior) != signature(item["observation"]):
                raise ValueError(f"Recomputed reference differs for {ticker}")
            checks["RECONFIRMED"] += 1
            rows[ticker] = item
        elif (
            not prior
            and rec["wy_state"] == "NO_BARS"
            and live["wyckoff"]["missing"].get(ticker) == "NO_BARS"
        ):
            checks["FILLED"] += 1
            rows[ticker] = item
    db.close()
    if not matched or not rows:
        raise ValueError("No corroboration or no gaps to fill")
    print(day, checks, "Corroborated", matched, "Supplement", len(rows))
    record = {
        "version": VERSION,
        "day": day,
        "calendar": digest(list(days)),
        "source": live["archive_url"],
        "source_hash": hashlib.sha256(archive.read_bytes()).hexdigest(),
        "matched": matched,
        "checksum": digest(rows),
        "rows": rows,
    }
    blob = json.dumps(
        record, allow_nan=False, separators=(",", ":"), sort_keys=True
    ).encode()
    (dest / ("wyckoff-" + day.replace("-", "") + ".json.gz")).write_bytes(
        gzip.compress(blob, mtime=0)
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    for key in ("archive", "snapshot", "dbfile", "ya", "dest"):
        p.add_argument(key, type=Path)
    generate(**vars(p.parse_args()))
