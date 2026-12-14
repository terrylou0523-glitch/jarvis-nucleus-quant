import gzip
import hashlib
import os
import time
from pathlib import Path

import httpx
import pandas as pd

UA = os.environ.get("SEC_USER_AGENT", "")
import xml.etree.ElementTree as e


def reports():
    return pd.read_csv("out/reports.csv").rename(
        columns={
            "report": "accessionNumber",
            "public": "filingDate",
            "asof": "reportDate",
        }
    )


def capture(r, c):
    key = r.accessionNumber.replace("-", "")
    dest = Path("in/nport") / (r.accessionNumber + ".xml.gz")
    dest.parent.mkdir(exist_ok=True)
    u = f"https://www.sec.gov/Archives/edgar/data/36405/{key}/primary_doc.xml"
    if not dest.is_file():
        time.sleep(0.64)
        call = c.get(u)
        if call.status_code != 200:
            raise ValueError((r.filingDate, call.status_code))
        raw = call.content
        if b"edgarSubmission" not in raw:
            raise ValueError("no XML")
        dest.write_bytes(gzip.compress(raw, compresslevel=3, mtime=0))
    else:
        raw = gzip.decompress(dest.read_bytes())
    z = e.fromstring(raw)
    for el in z.iter():
        if "}" in el.tag:
            el.tag = el.tag.split("}")[-1]
    name = z.findtext(".//seriesName")
    print(
        r.reportDate,
        r.filingDate,
        r.accessionNumber,
        len(raw),
        name,
        len(z.findall(".//invstOrSec")),
        flush=True,
    )
    return z, u, hashlib.sha256(raw).hexdigest()


if __name__ == "__main__":
    if not UA:
        raise ValueError(
            "Set SEC_USER_AGENT with contact information for SEC downloads"
        )
    saved = pd.read_csv("out/reports.csv")
    with httpx.Client(
        timeout=55, follow_redirects=True, headers={"User-Agent": UA}
    ) as c:
        for row in saved.itertuples():
            from types import SimpleNamespace

            rec = SimpleNamespace(
                accessionNumber=row.report, filingDate=row.public, reportDate=row.asof
            )
            _, url, sig = capture(rec, c)
            assert url == row.url and sig == row.sha256
