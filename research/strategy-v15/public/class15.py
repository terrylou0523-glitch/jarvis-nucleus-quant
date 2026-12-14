"""Recover share-class facts from the SEC quarterly financial statement files.
Only retain ordinary shares outstanding and their own published filing dates.
"""

import csv
import gzip
import hashlib
import json
import os
import sys
import tempfile
import time
import zipfile
from pathlib import Path

import httpx
from months15 import V10, D

AGENT = os.environ.get(
    "EDGAR_AGENT",
    "Jarvis Equity Research contact github.com/terrylou0523-glitch/jarvis-nucleus-quant",
)
ROOT = D / "segmented"


def extract(path, target):
    with zipfile.ZipFile(path) as z:
        keys = {}
        with z.open("sub.txt") as f:
            cols = f.readline().decode().strip().split("\t")
            idx = [cols.index(c) for c in ["adsh", "cik", "form", "filed", "period"]]
            for raw in f:
                k, c, form, day, period = [
                    raw.rstrip().split(b"\t")[i].decode() for i in idx
                ]
                if (
                    not form.startswith(("10-K", "10-Q", "20-F", "40-F"))
                    or day > "20261211"
                ):
                    continue
                keys[k] = (c, form, day, period)
        with (
            z.open("num.txt") as f,
            gzip.open(target.with_suffix(".tmp"), "wt", compresslevel=3) as to,
        ):
            names = f.readline().decode().strip().split("\t")
            w = csv.writer(to)
            w.writerow(
                [
                    "cik",
                    "form",
                    "filed",
                    "period",
                    "accession",
                    "tag",
                    "end",
                    "segment",
                    "shares",
                ]
            )
            count = 0
            for raw in f:
                if b"StockSharesOutstanding\t" not in raw:
                    continue
                a = dict(zip(names, raw.decode("utf-8", "replace").split("\t")))
                if (
                    a["tag"]
                    not in (
                        "EntityCommonStockSharesOutstanding",
                        "CommonStockSharesOutstanding",
                    )
                    or a["adsh"] not in keys
                    or a["uom"] != "shares"
                    or a["coreg"]
                ):
                    continue
                c, b, d, e = keys[a["adsh"]]
                s = a["segments"]
                if (
                    a["ddate"] > d
                    or a["ddate"] < e
                    or not a["value"]
                    or float(a["value"]) <= 0
                ):
                    continue
                if s and (
                    "ClassOfStock=" not in s or "Treasury" in s or "Preferred" in s
                ):
                    continue
                w.writerow([c, b, d, e, a["adsh"], a["tag"], a["ddate"], s, a["value"]])
                count += 1
    target.with_suffix(".tmp").replace(target)
    return count


def get(client, name):
    url = (
        f"https://www.sec.gov/files/dera/data/financial-statement-data-sets/{name}.zip"
    )
    target = ROOT / (name + ".csv.gz")
    if target.exists() and (ROOT / (name + ".json")).exists():
        return
    reusable = V10 / "in" / (name + ".zip")
    with tempfile.TemporaryDirectory(dir=os.environ.get("SHARE_TMP")) as t:
        path = Path(t) / (name + ".zip")
        if reusable.exists():
            path = reusable
        else:
            time.sleep(2.0)
            with client.stream("GET", url) as res:
                if res.status_code in (403, 429):
                    raise SystemExit("SEC request limit, pause")
                res.raise_for_status()
                with path.open("wb") as f:
                    for chunk in res.iter_bytes():
                        f.write(chunk)
        with path.open("rb") as f:
            digest = hashlib.file_digest(f, "sha256").hexdigest()
        entries = extract(path, target)
        (ROOT / (name + ".json")).write_text(
            json.dumps(
                dict(url=url, sha256=digest, bytes=path.stat().st_size, entries=entries)
            )
            + "\n"
        )
        print(name, path.stat().st_size, entries, flush=True)


def collect():
    ROOT.mkdir(exist_ok=True)
    with httpx.Client(
        timeout=135, follow_redirects=True, headers={"User-Agent": AGENT}
    ) as client:
        jobs = [
            f"{y}q{m}"
            for y in range(2021, 2027)
            for m in range(1, 5)
            if "2021q3" <= f"{y}q{m}" <= "2026q3"
        ]
        for name in sys.argv[1:] or list(dict.fromkeys(["2025q1", "2026q3"] + jobs)):
            try:
                get(client, name)
            except (httpx.HTTPError, zipfile.BadZipFile) as exc:
                print("failed", name, str(exc)[:100], flush=True)


if __name__ == "__main__":
    collect()
