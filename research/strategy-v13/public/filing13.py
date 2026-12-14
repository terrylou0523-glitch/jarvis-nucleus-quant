"""Recreate the SEC evidence metadata required by payout13. Paths are relative to the study."""

import hashlib
import json
import time
from pathlib import Path

import httpx
import pandas as pd
from indexprobe import ua

ROOT = Path(__file__).resolve().parents[1]


def fetch():
    folder = ROOT / "releases/docs"
    folder.mkdir(parents=True, exist_ok=True)
    for r in pd.read_csv(ROOT / "evidence.csv").itertuples():
        assert r.url.startswith("https://www.sec.gov/Archives/edgar/data/")
        target = folder / (r.key + ".json")
        if target.exists():
            continue
        time.sleep(0.8)
        res = httpx.get(r.url, headers={"User-Agent": ua}, timeout=45)
        res.raise_for_status()
        assert (
            len(res.content) == r.size
            and hashlib.sha256(res.content).hexdigest() == r.sha256
        )
        target.write_text(
            json.dumps([r.url, r.public.replace("-", ""), r.size, r.sha256])
        )


if __name__ == "__main__":
    fetch()
