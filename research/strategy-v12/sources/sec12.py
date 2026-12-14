import gzip
import json
import os
import time
from pathlib import Path

import httpx
import pandas as pd

D = Path(__file__).resolve().parents[1] / "in"
V10 = Path(os.getenv("V10_HOME", D.parents[1] / "strategy-v10"))


def get(url, name):
    file = D / (name + ".gz")
    if not file.is_file():
        time.sleep(1.0)
        res = httpx.get(
            url,
            headers={
                "User-Agent": "Jarvis public equity research (github.com/terrylou0523-glitch/jarvis-nucleus-quant)"
            },
            timeout=60,
            follow_redirects=True,
        )
        if res.status_code != 200:
            raise RuntimeError((url, res.status_code))
        file.write_bytes(gzip.compress(res.content, compresslevel=3, mtime=0))
    return gzip.decompress(file.read_bytes())


def reports():
    f = json.load(open(V10 / "in/36405.json"))["filings"]
    groups = [pd.DataFrame(f["recent"])]
    for t in f["files"]:
        groups.append(
            pd.DataFrame(
                json.loads(
                    get("https://data.sec.gov/submissions/" + t["name"], t["name"])
                )
            )
        )
    files = pd.concat(groups, ignore_index=True)
    x = files[
        (files.form.isin(["N-Q", "N-CSR", "N-CSRS", "N-CSRS/A", "N-30D", "NPORT-EX"]))
        & (files.filingDate < "2019-11-30")
        & (files.filingDate >= "2002")
    ].copy()
    x["url"] = [
        "https://www.sec.gov/Archives/edgar/data/36405/"
        + i.accessionNumber.replace("-", "")
        + "/"
        + i.primaryDocument
        for i in x.itertuples()
    ]
    x[
        [
            "form",
            "filingDate",
            "reportDate",
            "accessionNumber",
            "primaryDocument",
            "size",
            "url",
        ]
    ].to_csv(D / "inventory.csv", index=False)
    return x
