"""Build a filing-date reference from saved public SEC submissions and timestamps.

Pass a directory of TICKER.gz (raw response, gzipped) and TICKER.json
(source, sha256, observed), the previous filing-dates.json and a completed
session YYYY-MM-DD. Output goes to stdout. No market data is re-dated.
"""

from datetime import datetime
import gzip
import hashlib
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.filing_snapshot import capture


def build(folder, previous, session):
    records = {}
    for path in sorted(folder.glob("*.gz")):
        ticker = path.stem
        cik = int(previous[ticker]["cik"])
        info = json.loads(path.with_suffix(".json").read_text())
        raw = gzip.decompress(path.read_bytes())
        if (info["source"] != f"https://data.sec.gov/submissions/CIK{cik:010d}.json"
                or hashlib.sha256(raw).hexdigest() != info["sha256"]):
            raise ValueError("Submission integrity failure")
        records[ticker] = capture(ticker, cik, raw, datetime.fromisoformat(info["observed"]), session)
    return dict(session=session, records=records)


if __name__ == "__main__":
    folder, prior, day = sys.argv[1:]
    print(json.dumps(build(Path(folder), json.loads(Path(prior).read_text()), day),
                     sort_keys=True, separators=(",", ":")))
