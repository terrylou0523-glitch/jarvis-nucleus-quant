"""Build the dated SEC metadata fallback from public archives, never from account data."""

import hashlib
import json
from pathlib import Path

from app.p10_market import reporting, write_cache

DAY = "2026-12-11"
ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "in"
REF = ROOT.parents[1] / "backend/app/reference/p10-issuers-20261211.json.gz"


def build():
    def local(url, _limit):
        yr, q = url.split("/")[-3:-1]
        return (SOURCE / f"master-{yr}q{q[-1]}.gz").read_bytes()

    dates, records = reporting(DAY, None, local)
    assert len(dates) >= 4000 and all(r["checked"] == DAY for r in records)
    tickers = (SOURCE / "sec_tickers.json").read_bytes()
    registry = {
        sym: str(cik)
        for cik, _name, sym, ex in json.loads(tickers)["data"]
        if ex in ("Nasdaq", "NYSE", "CBOE") and sym and str(cik) in dates
    }
    write_cache(
        REF,
        dict(
            day=DAY,
            records=records,
            issuers=registry,
            dates={cik: dates[cik] for cik in sorted(set(registry.values()))},
            sha256=hashlib.sha256(tickers).hexdigest(),
        ),
    )
    print(DAY, len(registry), REF.name)


if __name__ == "__main__":
    build()
