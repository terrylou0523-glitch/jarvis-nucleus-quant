"""Acquire the *fixed* incremental archive directly, without a preliminary return run.

Checks preserve the difference between a later download and the studied source.
Respect SEC rate limits and the vendor's data redistribution terms.
"""

import argparse
import csv
import hashlib
import json
import re

import httpx
from class15 import AGENT
from covers15 import ROOT, facts, receipt
from months15 import BASE, D
from more15 import fetch

SOURCES = BASE / "sources"
META = json.loads((SOURCES / "reference.json").read_text())


def filings():
    ROOT.mkdir(exist_ok=True, parents=True)
    with (
        (SOURCES / "covers.csv").open() as stream,
        httpx.Client(
            headers={"User-Agent": AGENT}, timeout=60, follow_redirects=True
        ) as client,
    ):
        for row in csv.DictReader(stream):
            acc = row["accession"]
            assert re.fullmatch(r"[0-9]{10}-[0-9]{2}-[0-9]{6}", acc)
            assert row["url"].startswith(
                "https://www.sec.gov/Archives/edgar/data/"
                + row["cik"]
                + "/"
                + acc.replace("-", "")
                + "/"
            )
            target = ROOT / (acc + ".json")
            if not target.is_file():
                body = receipt(client, row["url"])
                if hashlib.sha256(body).hexdigest() != row["sha256"]:
                    raise ValueError("Cover changed for " + acc)
                target.write_text(
                    json.dumps({**row, "cik": int(row["cik"]), "facts": facts(body)})
                    + "\n"
                )
            data = json.loads(target.read_text())
            assert all(str(data[k]) == v for k, v in row.items())


def tickers():
    D.mkdir(exist_ok=True)
    dest = D / "sec_tickers.json"
    if not dest.exists():
        with httpx.Client(
            headers={"User-Agent": AGENT}, timeout=45, follow_redirects=True
        ) as client:
            body = receipt(client, META["ticker_file"]["url"])
        assert json.loads(body)["data"]
        dest.write_bytes(body)
    if hashlib.sha256(dest.read_bytes()).hexdigest() != META["ticker_file"]["sha256"]:
        raise ValueError(
            "Current ticker file changed. Supply the recorded file for exact replication."
        )


def quotes():
    folder = D / "quotes"
    folder.mkdir(exist_ok=True, parents=True)
    changed = []
    for ticker, digest in META["quotes"].items():
        assert re.fullmatch(r"[A-Za-z0-9._^-]+", ticker)
        fetch(ticker)
        path = folder / (ticker + ".csv.gz")
        if (
            not path.is_file()
            or hashlib.sha256(path.read_bytes()).hexdigest() != digest
        ):
            changed.append(ticker)
    if changed:
        raise ValueError(
            "Missing or changed source. Check adjustments and do not claim an exact replication. "
            + ",".join(changed)
        )


def verify():
    from bulk15 import FILE

    with FILE.open("rb") as stream:
        assert (
            hashlib.file_digest(stream, "sha256").hexdigest() == META["bulk"]["sha256"]
        )
    assert json.loads((D / "extraction.json").read_text()) == META["extraction"]
    for name, ref in META["segmented"].items():
        assert json.loads((D / "segmented" / (name + ".json")).read_text()) == ref
    for name, digest in META["master"].items():
        assert hashlib.sha256((D / (name + ".gz")).read_bytes()).hexdigest() == digest
    for name, digest in META["monthly"].items():
        assert hashlib.sha256((D / "monthly" / name).read_bytes()).hexdigest() == digest


if __name__ == "__main__":
    options = {
        "filings": filings,
        "quotes": quotes,
        "tickers": tickers,
        "verify": verify,
    }
    cli = argparse.ArgumentParser()
    cli.add_argument("step", choices=options)
    options[cli.parse_args().step]()
