"""Download one official SEC financial facts archive. Preserve byte and date metadata."""

import os
from pathlib import Path

import bulk
from bulk import download

BASE = Path(__file__).resolve().parents[1]
D = BASE / "in"
FILE = Path(os.getenv("COMPANY_FACTS", D / "companyfacts.zip"))
URL = "https://www.sec.gov/Archives/edgar/daily-index/xbrl/companyfacts.zip"
if __name__ == "__main__":
    bulk.url = URL
    bulk.FILE = FILE
    bulk.D = D
    download()
