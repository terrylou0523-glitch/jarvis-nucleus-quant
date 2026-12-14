"""Derive a broad, strictly lagged US proxy. Public filings fix identities and membership."""

import csv
import gzip
import hashlib
import json
import os
import xml.etree.ElementTree as XML
from collections import defaultdict
from pathlib import Path

import pandas as pd
from months15 import V10, D

FLOW = Path(os.getenv("FLOW_FOLDER", D / "flow"))
REPAIRS = {
    "84615Q103": "SPCX",
    "438516205": "HON",
    "43849R105": "HONA",
    "G2004J103": "CCL",
    "26614N201": "DD",
    "314352105": "FDXF",
    "30233Q108": "XOM",
    "30609A109": "OKE",
}


def known():
    mapping = {}
    for row in csv.DictReader((FLOW / "crosswalk.csv").open()):
        yr = int(row["year"])
        if yr < 2019:
            continue
        key = str(yr) + "Q" + str(row["quarter"])
        body = (FLOW / "crosswalk" / (row["acc"] + ".json")).read_bytes()
        assert hashlib.sha256(body).hexdigest() == row["sha256"]
        grouped = defaultdict(set)
        for ticker, issuer, cl, cusip, *more in json.loads(body)["data"]:
            if ticker and cusip and len(cusip) == 9:
                grouped[cusip].add(ticker.strip().replace(".", "-"))
        mapping[key] = grouped
    return mapping


def build():
    names = known()
    parts = []
    for f in pd.read_csv(V10 / "out/reports.csv").itertuples():
        if f.asof < "2021-09-30":
            continue
        key = pd.Period(f.asof, freq="Q")
        body = gzip.decompress((V10 / "in/nport" / (f.report + ".xml.gz")).read_bytes())
        assert hashlib.sha256(body).hexdigest() == f.sha256
        root = XML.fromstring(body)
        for item in root.iter():
            item.tag = item.tag.split("}")[-1]
        assert root.findtext(".//seriesId") == "S000002848"
        symbols = []
        for row in root.findall(".//invstOrSec"):
            if any(
                (row.findtext(a) or "").strip() != b
                for a, b in [
                    ("assetCat", "EC"),
                    ("payoffProfile", "Long"),
                    ("curCd", "USD"),
                    ("invCountry", "US"),
                    ("units", "NS"),
                ]
            ):
                continue
            balance, value = (
                float(row.findtext("balance")),
                float(row.findtext("valUSD")),
            )
            if min(balance, value) <= 0:
                continue
            cusip = row.findtext("cusip").strip()
            ticker = ""
            source = ""
            for j in range(5):
                g = names.get(str(key - j), {}).get(cusip, [])
                if len(g) == 1:
                    ticker = next(iter(g))
                    source = str(key - j)
                    break
            if not ticker and cusip in REPAIRS:
                ticker = REPAIRS[cusip]
                source = "review"
            symbols.append(
                dict(
                    public=f.public,
                    asof=f.asof,
                    ticker=ticker,
                    code=cusip,
                    name=row.findtext("name"),
                    title=row.findtext("title"),
                    weight=value,
                    quote=value / balance,
                    link=source,
                )
            )
        symbols.sort(key=lambda x: (-x["weight"], x["code"]))
        assert len(symbols) == f.eligible
        parts.extend([dict(**r, n=j) for j, r in enumerate(symbols, 1)])
    result = pd.DataFrame(parts)
    print(
        result.assign(
            linked=result.ticker.ne(""),
            missingbig=(result.n <= 1000) & result.ticker.eq(""),
        )
        .groupby("asof")
        .agg({"code": "size", "linked": "sum", "missingbig": "sum"})
    )
    result.to_csv(
        D / "all_fund.csv.gz", index=False, compression={"method": "gzip", "mtime": 0}
    )


if __name__ == "__main__":
    build()
