"""Read a fresh exchange listing directory for each market sweep."""

import csv
import io
import re
import urllib.request


def _standard_symbol(native):
    return native.replace(".", "-").replace("$", "-P").upper()


def _instrument_symbol(row):
    """Resolve NYSE/NYSE American derivatives without guessing from a final letter.

    For example, the exchange publishes three different IDs for an instrument
    whose quote symbol ends in -WT. An ordinary class W must keep -W.
    """
    if row.get("Exchange") not in ("N", "A"):
        return None
    match = re.fullmatch(r"([A-Z][A-Z0-9]*)\.([A-Z])", row.get("ACT Symbol") or "")
    if not match:
        return None
    root, code = match.groups()
    cqs, nasdaq = row.get("CQS Symbol"), row.get("NASDAQ Symbol")
    name = row.get("Security Name") or ""
    if (cqs, nasdaq) == (f"{root}.WS.{code}", f"{root}+{code}"):
        kind, suffix = "warrant", "WT" + code
    elif code == "W" and (cqs, nasdaq) == (root + ".WS", root + "+"):
        kind, suffix = "warrant", "WT"
    elif code == "U" and (cqs, nasdaq) == (root + ".U", root + "="):
        kind, suffix = "unit", "UN"
    elif code == "R" and (cqs, nasdaq) == (root + "r", root + "^"):
        kind, suffix = "right", "RI"
    else:
        return None
    if not re.search(rf"\b{kind}s?\b", name, re.IGNORECASE):
        return None
    return f"{root}-{suffix}"


def listing_aliases(roster, decisions):
    """Search the actual decision by exchange ID or prior display spelling."""
    aliases = {}
    for symbol, listing in roster.items():
        native = listing.get("listing_symbol")
        if not native or native == symbol:
            continue
        for alias in (native.upper(), _standard_symbol(native)):
            if alias not in decisions:
                aliases[alias] = symbol
    return aliases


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
            # Preserve every venue in the listing feeds.
            if row.get("Test Issue") != "N" or row.get("ETF") != "N":
                continue
            native = row.get("Symbol") or row["ACT Symbol"]
            instrument = _instrument_symbol(row)
            symbol = instrument or _standard_symbol(native)
            listing = {
                "listing_symbol": native,
                "name": row["Security Name"],
                "venue": row.get("Exchange") or "NASDAQ",
            }
            if instrument:
                listing.update(
                    cqs_symbol=row["CQS Symbol"], nasdaq_symbol=row["NASDAQ Symbol"]
                )
            if symbol in universe and universe[symbol] != listing:
                raise ValueError(f"Two different listings resolve to {symbol}")
            universe[symbol] = listing
            added += 1
        if not added:
            raise ValueError(f"Empty listing directory: {file}")
    return universe
