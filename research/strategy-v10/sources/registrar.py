import collections
import csv
import hashlib
import json
from pathlib import Path

import pandas as pd
from nport import capture, reports

root = Path("in/symbols")
ref = []
items = []
qstock = {}
for row in csv.DictReader(
    Path("../stock-alpha-v5/flow/crosswalk.csv").read_text().splitlines()
):
    yyyy = int(row["year"])
    quarter = int(row["quarter"])
    key = f"{yyyy}Q{quarter}"
    if yyyy < 2019:
        continue
    body = Path("../stock-alpha-v5/flow/crosswalk", row["acc"] + ".json").read_bytes()
    assert hashlib.sha256(body).hexdigest() == row["sha256"]
    cross = collections.defaultdict(set)
    for ticker, issuer, cl, cusip, *more in json.loads(body)["data"]:
        if ticker and cusip and len(cusip) == 9:
            cross[cusip].add(ticker.strip().replace(".", "-"))
    qstock[key] = cross


def text(el, k):
    return str(el.findtext(k) or "").strip()


for r in reports().sort_values("reportDate").itertuples():
    z, u, digest = capture(r, None)
    assert z.findtext(".//seriesId") == "S000002848"
    p = pd.Period(r.reportDate, freq="Q")
    row = {
        "asof": r.reportDate,
        "public": r.filingDate,
        "report": r.accessionNumber,
        "url": u,
        "sha256": digest,
        "name": z.findtext(".//seriesName"),
    }
    docs = z.findall(".//invstOrSec")
    ranks = []
    for doc in docs:
        if any(
            text(doc, t) != v
            for t, v in {
                "assetCat": "EC",
                "payoffProfile": "Long",
                "curCd": "USD",
                "invCountry": "US",
                "units": "NS",
            }.items()
        ):
            continue
        amt = float(text(doc, "valUSD"))
        bal = float(text(doc, "balance"))
        if amt <= 0 or bal <= 0:
            continue
        cusip = text(doc, "cusip")
        name = text(doc, "name")
        title = text(doc, "title")
        ranks.append(
            {
                "asof": r.reportDate,
                "public": r.filingDate,
                "cusip": cusip,
                "name": name,
                "title": title,
                "value": amt,
                "quote": amt / bal,
                "weight": float(text(doc, "pctVal")),
            }
        )
    ranks = sorted(ranks, key=lambda v: (-v["value"], v["cusip"]))
    row.update(
        {
            "count": len(docs),
            "eligible": len(ranks),
            "unique": len({t["cusip"] for t in ranks[:500]}),
            "top500_pct": sum(t["weight"] for t in ranks[:500]),
        }
    )
    for i, t in enumerate(ranks[:500]):
        match = ""
        for delta in range(5):
            key = str(p - delta)
            syms = qstock.get(key, {}).get(t["cusip"], [])
            if len(syms) == 1:
                match = next(iter(syms))
                break
        items.append(
            dict(rank=i + 1, **t, ticker=match, mapped_at=key if match else "")
        )
    row["linked"] = sum(bool(v["ticker"]) for v in items[-500:])
    ref.append(row)
pd.DataFrame(ref).to_csv("out/reports.csv", index=False)
data = pd.DataFrame(items)
data.to_csv("in/rosters.csv", index=False)
print(
    "n",
    len(data),
    "names",
    data.cusip.nunique(),
    "matched",
    data.ticker.ne("").sum(),
    data[data.ticker == ""].cusip.nunique(),
)
print(
    "gaps", data[data.ticker == ""].drop_duplicates("cusip").name.str[:15].tolist()[:22]
)
