"""Read the cover-page outstanding-share facts filed for class-specific omissions.
Get only requested quarters and throttle EDGAR. Stop on a service limit.
"""

import gzip
import hashlib
import json
import re
import sys
import time
from datetime import date, timedelta

import httpx
import pandas as pd
from class15 import AGENT
from lxml import html
from months15 import D

ROOT = D / "covers"


def receipt(c, url):
    time.sleep(0.7)
    r = c.get(url)
    if r.status_code in (403, 429):
        raise SystemExit("SEC rate limited")
    r.raise_for_status()
    return r.content


def declarations(c, cik):
    path = ROOT / f"{cik}.json.gz"
    if not path.exists():
        body = receipt(c, f"https://data.sec.gov/submissions/CIK{cik:010d}.json")
        path.write_bytes(gzip.compress(body, mtime=0))
    f = pd.DataFrame(
        json.loads(gzip.decompress(path.read_bytes()))["filings"]["recent"]
    )
    f = f[
        f.form.isin(["10-Q", "10-K", "10-K/A", "10-Q/A"])
        & f.filingDate.between("2021-06-01", "2026-12-10")
        & f.reportDate.ge("2021-04-01")
    ]
    return f


def text(el):
    return "".join(el.itertext()).strip()


def facts(body):
    page = html.fromstring(
        body, parser=html.HTMLParser(huge_tree=True, encoding="utf-8")
    )
    contexts = {}
    for el in page.iter("xbrli:context", "context"):
        asof = next((text(v) for v in el.iter("xbrli:instant", "instant")), None)
        dims = [
            text(v).split(":")[-1]
            for v in el.iter("xbrldi:explicitmember", "explicitmember")
        ]
        contexts[el.get("id")] = (asof, dims)
    result = []
    for el in page.iter("ix:nonfraction"):
        if (
            el.get("name", "").split(":")[-1].lower()
            != "entitycommonstocksharesoutstanding"
        ):
            continue
        end, dims = contexts.get(el.get("contextref"), (None, []))
        s = re.sub(r"[\$,\s\u200b]", "", text(el))
        if not end or not re.fullmatch(r"[\d.]+", s):
            continue
        result.append(
            dict(
                end=end,
                class_key=" ".join(dims),
                shares=float(s) * 10 ** int(el.get("scale") or 0),
                display=s,
                scale=int(el.get("scale") or 0),
            )
        )
    return result


def get(c, cik, kind):
    path = ROOT / (kind.accessionNumber + ".json")
    if path.exists():
        return json.loads(path.read_text())
    loc = (
        "https://www.sec.gov/Archives/edgar/data/"
        + str(cik)
        + "/"
        + kind.accessionNumber.replace("-", "")
        + "/"
        + kind.primaryDocument
    )
    body = receipt(c, loc)
    result = facts(body)
    record = dict(
        cik=cik,
        accession=kind.accessionNumber,
        filed=kind.filingDate,
        form=kind.form,
        url=loc,
        sha256=hashlib.sha256(body).hexdigest(),
        facts=result,
    )
    path.write_text(json.dumps(record) + "\n")
    return record


def run(tickers):
    ROOT.mkdir(exist_ok=True)
    source = pd.read_csv(
        D / "capital.csv.gz",
        usecols=["asset", "cik", "day", "price", "n", "shares", "weight", "quote"],
        keep_default_na=False,
    )
    ids = (
        pd.read_csv(D / "universe.csv.gz", keep_default_na=False)
        .sort_values("asof")
        .drop_duplicates("asset", keep="last")
        .set_index("asset")
        .cik.to_dict()
    )
    for t in ["DHI", "F", "PNFP", "DKNG", "XOM", "SKYD"]:
        source.loc[source.asset == t, "cik"] = ids.get(t, 0)
    source = source[source.cik.gt(0) & source.price.ne("")]
    if tickers:
        source = source[source.asset.isin(tickers)]
    else:
        source = source[(source.n.le(650) & source.shares.eq(""))]
    with httpx.Client(
        timeout=55, follow_redirects=True, headers={"User-Agent": AGENT}
    ) as c:
        for cik, g in source.groupby("cik"):
            try:
                rows = declarations(c, cik)
                chosen = set()
                for d in sorted(set(g.day)):
                    f = rows[
                        (rows.filingDate < d)
                        & (
                            rows.reportDate
                            >= (date.fromisoformat(d) - timedelta(days=185)).isoformat()
                        )
                    ]
                    if len(f):
                        chosen.add(f.iloc[0].accessionNumber)
                found = 0
                for row in rows[rows.accessionNumber.isin(chosen)].itertuples():
                    try:
                        x = get(c, cik, row)
                        found += int(bool(x["facts"]))
                    except (httpx.HTTPError, ValueError) as exc:
                        print(
                            "problem",
                            cik,
                            row.accessionNumber,
                            type(exc).__name__,
                            flush=True,
                        )
                print(g.asset.iloc[0], cik, found, len(chosen), flush=True)
            except (httpx.HTTPError, ValueError) as exc:
                print("source problem", cik, str(exc)[:120], flush=True)


if __name__ == "__main__":
    run(sys.argv[1:])
