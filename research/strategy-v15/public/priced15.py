"""Evidence for positions first found in the P10 portability review."""

import os

import duckdb
import pandas as pd
from evaluate import tag
from replica15 import D
from transfer15 import NDX, panel

BASE = D.parent


def build():
    records = pd.read_csv(BASE / "evidence.csv").set_index("key")

    def source(key):
        row = records.loc[key]
        return row.url, row.public.replace("-", ""), int(row["size"]), row.sha256

    p = panel(NDX)
    last = "2024-03-15"
    t = "SPLK"
    value = float(p.raw[p.days.index(last), p.bylabel[t]])
    url, date, size, sha = source("SPLK")
    assert date == "20240318" and abs(157 / value - 1) < 0.01
    doc = [dict(key=t, url=url, public="2024-03-18", size=size, sha256=sha)]
    result = [
        dict(
            asset=t,
            issuer="Splunk",
            last_session=last,
            evidence="filings",
            evidence_by="2024-03-18",
            cash_usd=157.0,
            stock="",
            ratio=0.0,
            quote_by="",
            gross_recovery=157.0 / value,
            release="2024-04-15",
            source=t,
            note="Cash acquisition by Cisco.",
        )
    ]
    prices = duckdb.sql(
        "select price from read_parquet(?) where id=50200 and d='1997-12-16'",
        params=[os.environ["TAPE"]],
    ).fetchall()
    assert len(prices) == 1
    stock = float(prices[0][0])
    recoveries = {
        "z001": ("CZR ITT", 67.50, "ITT cash offer."),
        "z002": ("CFB WB", 0.0, "Wachovia common exchange, first subsequent close."),
        "z003": ("ARBA", 45.0, "SAP cash acquisition."),
        "z004": ("PNRA", 315.0, "Panera cash acquisition."),
        "z005": ("OSH", 39.0, "CVS cash acquisition."),
    }
    ids = {tag(i): i for i in range(10000, 200000)}
    for r in pd.read_csv(BASE / "sources/settlements.csv").itertuples():
        found = duckdb.sql(
            "select price from read_parquet(?) where id=? and d=?",
            params=[os.environ["TAPE"], ids[r.asset], r.last_session],
        ).fetchall()
        assert len(found) == 1
        symbols, cash, note = recoveries[r.key]
        dates = []
        for k in symbols.split():
            url, date, size, sha = source(k)
            dt = pd.to_datetime(date).date().isoformat()
            assert dt < r.day
            doc.append(dict(key=k, url=url, public=dt, size=size, sha256=sha))
            dates.append(dt)
        ratio = 0.63 if r.key == "z002" else 0.0
        gross = (cash + ratio * stock) / abs(float(found[0][0]))
        assert gross > 0
        result.append(
            dict(
                asset=r.asset,
                issuer=r.name,
                last_session=r.last_session,
                evidence="filings",
                evidence_by=max(dates),
                cash_usd=cash,
                stock="Wachovia" if ratio else "",
                ratio=ratio,
                quote_by="1997-12-16" if ratio else "",
                gross_recovery=gross,
                release=r.day,
                source=symbols,
                note=note,
            )
        )
    pd.DataFrame(result).to_csv(
        BASE / "additional.csv", index=False, float_format="%.14g"
    )
    pd.DataFrame(doc).to_csv(BASE / "evidence.csv", index=False)


if __name__ == "__main__":
    build()
