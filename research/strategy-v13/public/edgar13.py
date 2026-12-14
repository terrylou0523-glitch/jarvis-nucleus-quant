"""Stream the official SEC daily ZIP. Read each member at most once and verify CRC32."""

import csv
import gzip
import json
import os
import struct
import zlib
from pathlib import Path

import orjson
from bulk import FILE, HERE, D

LIMIT = "2026-12-11"


def members(file):
    # Stream local headers without a million-entry in-memory index.
    n = 0
    while True:
        header = file.read(30)
        if header[:4] == b"PK\x01\x02":
            break
        magic, ver, flags, compression, mt, md, crc, packed, size, nlen, alen = (
            struct.unpack("<4s5H3I2H", header)
        )
        assert (
            magic == b"PK\x03\x04"
            and compression in (0, 8)
            and not flags & 9
            and packed != 2**32 - 1
        )
        name = file.read(nlen).decode()
        file.read(alen)
        payload = file.read(packed)
        n += 1
        yield n, name, crc, compression, size, payload
    assert n == 1002323


def unpack(m):
    n, name, crc, compression, size, payload = m
    raw = zlib.decompress(payload, -15) if compression == 8 else payload
    assert len(raw) == size and zlib.crc32(raw) == crc
    return orjson.loads(raw)


def keep_ci():
    import duckdb

    v8 = Path(os.getenv("V8_HOME", HERE.parent / "strategy-v8-9")) / "investigation"
    q = duckdb.connect(config={"threads": "2", "memory_limit": "560MB"})
    pairs = q.sql(
        f"""select distinct c.cik::int as cik from read_parquet('{v8}/cik_gvkey.pq')c inner join read_parquet('{v8}/gvkey_permco_permno.pq')g on c.gvkey=g.gvkey where coalesce(try_cast(g.linkenddt as int),20991231)>=20040901 and coalesce(c.sec_end_date,20991231)>=20040101 and c.cik>0 """
    ).fetchall()
    q.close()
    return set(int(a[0]) for a in pairs) | {
        int(a[0])
        for a in json.loads(
            Path(os.getenv("CURRENT_TICKERS", "/tmp/review-sec.json")).read_bytes()
        )["data"]
    }


def pull():
    meta = json.loads((D / "sec_bulk.json").read_text())
    assert FILE.stat().st_size == meta["size"] and "sha256" in meta
    take = keep_ci()
    target = D / "events.csv.gz"
    print("Search", len(take), "filers", flush=True)
    names = {}
    parts = set()
    docs = 0
    hits = 0
    untagged = 0
    with (
        FILE.open("rb") as f,
        gzip.open(D / "working.gz", "wt", compresslevel=3, newline="") as out,
    ):
        write = csv.writer(out)
        write.writerow(
            ["cik", "accession", "filed", "report", "accepted", "doc", "items"]
        )
        for m in members(f):
            n, name = m[:2]
            if n % 100000 == 0:
                print(n, docs, len(names), hits, flush=True)
            if (
                not name.startswith("CIK")
                or not name[3:13].isdigit()
                or int(name[3:13]) not in take
            ):
                continue
            cik = int(name[3:13])
            try:
                q = unpack(m)
            except orjson.JSONDecodeError as e:
                raise ValueError(name) from e
            if "filings" in q:
                assert int(q["cik"]) == cik
                names[cik] = {
                    "name": q["name"],
                    "sic": q["sic"],
                    "tickers": q["tickers"],
                    "files": [
                        i["name"]
                        for i in q["filings"]["files"]
                        if i["filingTo"] >= "2004-08-01"
                    ],
                }
                entries = q["filings"]["recent"]
            else:
                parts.add(name)
                entries = q
            docs += 1
            for i, form in enumerate(entries["form"]):
                if form != "8-K":
                    continue
                date = entries["filingDate"][i]
                if not "2004-08-01" <= date <= LIMIT:
                    continue
                items = entries["items"][i] or ""
                if not items:
                    untagged += 1
                if "2.02" not in items.replace(" ", "").split(","):
                    continue
                hits += 1
                write.writerow(
                    [
                        cik,
                        entries["accessionNumber"][i],
                        date,
                        entries["reportDate"][i],
                        entries["acceptanceDateTime"][i],
                        entries["primaryDocument"][i],
                        items,
                    ]
                )
    unfilled = sorted({file for q in names.values() for file in q["files"]} - parts)
    print(
        "archive totals",
        n,
        docs,
        len(names),
        hits,
        untagged,
        "missing subsidiary files",
        len(unfilled),
        flush=True,
    )
    (D / "names.json").write_bytes(orjson.dumps(names, option=orjson.OPT_NON_STR_KEYS))
    (D / "extract.json").write_text(
        json.dumps(
            dict(
                members=n,
                docs=docs,
                matched=len(names),
                requested=len(take),
                raw_hits=hits,
                no_items=untagged,
                missing_files=unfilled,
            ),
            indent=2,
        )
        + "\n"
    )
    (D / "working.gz").replace(target)


if __name__ == "__main__":
    pull()
