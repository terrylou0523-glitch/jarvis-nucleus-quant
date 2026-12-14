"""Retrieve only the relevant SEC filing, with an auditable public date and SHA-256."""

import hashlib
import html
import json
import re
import sys
import time

import httpx
import pandas as pd
from indexprobe import ua
from size14 import BASE, D

FOLDER = BASE / "releases/docs"


def jobs():
    x = pd.read_csv(D / "docs.csv").drop_duplicates(["asset", "file"])
    x = x[x.form.isin(["8-K", "8-K/A", "SC TO-T/A", "SC 14D9/A", "6-K"])]
    q = x[x.form.eq("8-K")].copy()
    q["score"] = (
        q.gap.abs()
        + 100 * (~q.content.fillna("").str.contains("2.01|3.01|5.01", regex=True))
        - 10 * q.content.fillna("").str.contains("2.01", regex=False).astype(int)
    )
    q = q.sort_values(["asset", "score", "day"]).drop_duplicates("asset")
    v = (
        x[(~x.asset.isin(q.asset)) & (x.gap >= -3)]
        .sort_values("gap")
        .drop_duplicates("asset")
    )
    a = pd.concat([q, v], ignore_index=True).sort_values("day")
    a.to_csv(D / "filings.csv", index=False)
    return {r.asset: r.file for r in a.itertuples()}


def get(jobs):
    FOLDER.mkdir(exist_ok=True, parents=True)
    with httpx.Client(
        timeout=45, headers={"User-Agent": ua}, follow_redirects=True
    ) as c:
        for key, ref in jobs.items():
            if not re.fullmatch(r"[a-zA-Z0-9_-]+", key) or not re.fullmatch(
                r"[0-9]+/[0-9-]+", ref
            ):
                raise ValueError(key)
            dest = FOLDER / (key + ".txt")
            if dest.exists():
                continue
            url = "https://www.sec.gov/Archives/edgar/data/" + ref + ".txt"
            time.sleep(0.85)
            try:
                res = c.get(url)
            except httpx.TransportError as e:
                print(key, type(e).__name__, flush=True)
                continue
            if res.status_code in (429, 403):
                raise SystemExit("pause on server response")
            if res.status_code != 200:
                print(key, res.status_code, flush=True)
                continue
            raw = res.content
            parts = raw.decode("utf-8", errors="replace").split("</DOCUMENT>")
            texts = []
            for s in parts[:10]:
                if "<TYPE>GRAPHIC" in s:
                    continue
                s = re.sub(r"(?is)<(style|script|ix:header).*?</\1>", " ", s)
                texts.append(
                    " ".join(html.unescape(re.sub(r"<[^>]+>", " ", s)).split())
                )
            dt = re.search(r"FILED AS OF DATE:\s*(\d{8})", texts[0])
            if not dt:
                print("no timestamp", key)
                continue
            dest.with_suffix(".json").write_text(
                json.dumps([url, dt[1], len(raw), hashlib.sha256(raw).hexdigest()])
            )
            dest.write_text("\n".join(texts))
            print(key, dt[1], len(raw), flush=True)


if __name__ == "__main__":
    if sys.argv[1:]:
        get(dict(v.split("=", 1) for v in sys.argv[1:]))
    else:
        get(jobs())
