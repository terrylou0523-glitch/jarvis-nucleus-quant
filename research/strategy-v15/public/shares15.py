"""Capture company share disclosures as filed. Never backfill the current number of shares."""

import csv
import gzip
import hashlib
import json
import zipfile

import orjson
from bulk15 import FILE, D


def collect():
    meta = json.loads((D / "sec_bulk.json").read_text())
    with FILE.open("rb") as f:
        assert hashlib.file_digest(f, "sha256").hexdigest() == meta["sha256"]
    with (
        zipfile.ZipFile(FILE) as z,
        gzip.open(D / "shares.csv.gz", "wt", compresslevel=3) as f,
    ):
        ordered = sorted(z.infolist(), key=lambda p: p.header_offset)
        print("members", len(ordered), flush=True)
        w = csv.writer(f)
        w.writerow(
            ["cik", "issuer", "tag", "end", "filed", "form", "accession", "shares"]
        )
        issuers = set()
        hits = 0
        empty = []
        for i, part in enumerate(ordered):
            if not part.filename.endswith(".json"):
                continue
            raw = orjson.loads(z.read(part))
            cik = int(part.filename[3:-5])
            assert int(raw.get("cik") or cik) == cik
            if "facts" not in raw:
                empty.append(part.filename)
                continue
            for key, tag in [
                ("dei", "EntityCommonStockSharesOutstanding"),
                ("us-gaap", "CommonStockSharesOutstanding"),
                ("ifrs-full", "NumberOfSharesOutstanding"),
            ]:
                info = raw["facts"].get(key, {}).get(tag, {}).get("units", {})
                for fact in info.get("shares", []):
                    if not "2017-01-01" <= fact["filed"] <= "2026-12-11":
                        continue
                    if (
                        fact["end"] < "2016-06-01"
                        or fact["end"] > fact["filed"]
                        or fact["val"] <= 0
                    ):
                        continue
                    w.writerow(
                        (
                            cik,
                            raw.get("entityName", ""),
                            tag,
                            fact["end"],
                            fact["filed"],
                            fact["form"],
                            fact["accn"],
                            fact["val"],
                        )
                    )
                    issuers.add(cik)
                    hits += 1
            if i % 3500 == 0:
                print(i, hits, len(issuers), flush=True)
        print("complete", hits, len(issuers))
        (D / "extraction.json").write_text(
            json.dumps(
                dict(
                    members=len(ordered),
                    records=hits,
                    issuers=len(issuers),
                    empty=empty,
                )
            )
            + "\n"
        )


if __name__ == "__main__":
    collect()
