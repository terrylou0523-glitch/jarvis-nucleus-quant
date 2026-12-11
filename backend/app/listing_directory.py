"""Read a fresh exchange listing directory for each market sweep."""

import csv
import io
import urllib.request


def listed_equities():
    universe = {}
    for file in ("nasdaqlisted", "otherlisted"):
        url = f"https://www.nasdaqtrader.com/dynamic/SymDir/{file}.txt"
        with urllib.request.urlopen(url, timeout=25) as response:
            content = response.read().decode("utf-8-sig")
        if "File Creation Time:" not in content:
            raise ValueError(f"Incomplete listing directory: {file}")
        added = 0
        for row in csv.DictReader(io.StringIO(content), delimiter="|"):
            # Nasdaq, NYSE and NYSE American. Exclude ETFs and test instruments.
            if row.get("Test Issue") != "N" or row.get("ETF") != "N":
                continue
            if file == "otherlisted" and row["Exchange"] not in {"A", "N"}:
                continue
            native = row.get("Symbol") or row["ACT Symbol"]
            symbol = native.replace(".", "-").replace("$", "-P").upper()
            universe[symbol] = {"listing_symbol": native, "name": row["Security Name"]}
            added += 1
        if not added:
            raise ValueError(f"Empty listing directory: {file}")
    return universe
