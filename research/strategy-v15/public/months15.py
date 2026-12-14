"""Collect last-trading-day nominal closes for all symbols from DoltHub."""

import gzip
import json
import os
import time
from pathlib import Path

import httpx
import pandas as pd

BASE = Path(__file__).resolve().parents[1]
D = BASE / "in"
V10 = Path(os.getenv("V10_HOME", BASE.parent / "strategy-v10"))


def acquire():
    dates = pd.read_csv(V10 / "in/quotes/^GSPC.csv.gz").date
    dates = dates[dates >= "2026-01-29"].groupby(dates.str[:7]).last()
    root = D / "monthly"
    root.mkdir(exist_ok=True)
    url = "https://www.dolthub.com/api/v1alpha1/post-no-preference/stocks"
    with httpx.Client(timeout=130, follow_redirects=True) as client:
        for day in ["2023-06-30", *dates]:
            items = []
            for j in range(21):
                page = root / f"{day}-{j}.json.gz"
                key = items[-1]["act_symbol"] if items else ""
                assert "'" not in key
                stmt = f"select act_symbol,close,volume from ohlcv where date='{day}' and act_symbol>'{key}' order by act_symbol limit 900"
                if day == "2023-06-30":
                    stmt = f"select act_symbol,close,volume from ohlcv where date='{day}' order by act_symbol limit 900 offset {j * 900}"
                if not page.is_file():
                    time.sleep(1.1)
                    r = client.get(url, params={"q": stmt})
                    r.raise_for_status()
                    data = r.json()
                    if data.get("query_execution_status") != "Success":
                        raise ValueError(str(data)[:180])
                    page.write_bytes(gzip.compress(r.content, mtime=0))
                data = json.loads(gzip.decompress(page.read_bytes()))
                assert data["sql_query"] == stmt
                values = data["rows"]
                items += values
                if len(values) < 900:
                    break
            assert len(items) > 6000 and len(
                set(v["act_symbol"] for v in items)
            ) == len(items)
            print(day, len(items), flush=True)


if __name__ == "__main__":
    acquire()
