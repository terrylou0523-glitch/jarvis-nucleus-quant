"""Source current reporting forms and dates for the independent Jarvis domestic-issuer filter."""

import gzip
import hashlib
import time

import httpx
from class15 import AGENT
from months15 import D


def collect():
    with httpx.Client(
        follow_redirects=True, timeout=60, headers={"User-Agent": AGENT}
    ) as client:
        for yr, quarter in [(2026, 4), (2026, 3), (2026, 2), (2026, 1), (2025, 4)]:
            target = D / f"master-{yr}q{quarter}.gz"
            if not target.exists():
                time.sleep(0.8)
                r = client.get(
                    f"https://www.sec.gov/Archives/edgar/full-index/{yr}/QTR{quarter}/master.gz"
                )
                print(r.status_code, len(r.content), flush=True)
                if r.status_code in [403, 429]:
                    break
                if r.status_code != 200:
                    continue
                data = gzip.decompress(r.content)
                if b"CIK|Company Name|" in data:
                    target.write_bytes(r.content)
            if target.exists():
                raw = target.read_bytes()
                print(
                    yr, quarter, len(raw), hashlib.sha256(raw).hexdigest(), flush=True
                )


if __name__ == "__main__":
    collect()
