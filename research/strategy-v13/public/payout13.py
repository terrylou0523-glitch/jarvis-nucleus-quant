"""Liquidation values for additional 8-K study claimants. No restricted closing prices exported."""

import json
import os

import duckdb
import pandas as pd
from evaluate import tag
from events13 import D, foundation

IDS = {
    "FIS": "284e4fd9fbfd",
    "VRX": "3573ceb2a983",
    "ETP": "2c357ce70cc9",
    "ACT": "3f0c329924a1",
    "BDX": "21ef65da5960",
    "MPC": "5cf9a906ee51",
    "LHX": "802fc2079414",
}


def build():
    need = pd.read_csv(D / "need.csv").set_index("asset")
    folder = D.parent
    grid = duckdb.connect()
    grid.execute("set threads=2")
    prices = grid.sql(
        """select d,id,price from (select id,d,price from read_parquet(?) union all select id,d,price from read_parquet(?)) where d in ('2006-11-10','2010-09-28','2012-10-05','2014-07-01','2015-03-17','2018-10-01','2019-07-01') and price>0""",
        params=[os.environ["TAPE"], os.environ["OTHER_TYPES"]],
    ).df()
    prices["security"] = prices.id.map(tag)
    prices["day"] = prices.d.dt.strftime("%Y-%m-%d")
    by = prices.set_index(["day", "security"]).price
    reg = []
    docs = {}
    markets = {u: foundation(u) for u in need.kind.unique()}

    def add(asset, name, filings, cash, stock="", ratio=0.0, note=""):
        item = need.loc[asset]
        p = markets[item.kind]
        h = p.days.index(item.last_session)
        last = float(p.raw[h, p.bylabel[asset]])
        quote = p.days[h + 1] if stock else ""
        price = float(by[quote, IDS[stock]]) if stock else 0.0
        sources = []
        for k in filings.split():
            url, d, size, digest = json.loads(
                (folder / "releases/docs" / (k + ".json")).read_text()
            )
            date = pd.to_datetime(d, format="%Y%m%d").date().isoformat()
            docs[k] = dict(key=k, url=url, public=date, sha256=digest, size=size)
            sources.append(date)
        assert max(sources) < item.day and quote < item.day
        gross = (cash + ratio * price) / last
        reg.append(
            dict(
                kind=item.kind,
                asset=asset,
                last_session=item.last_session,
                issuer=name,
                evidence="filings",
                evidence_by=max(sources),
                cash_usd=cash,
                stock=stock,
                ratio=ratio,
                quote_by=quote,
                gross_recovery=gross,
                release=item.day,
                source=filings,
                note=note,
            )
        )

    add(
        "b4b42cbf5375",
        "Fidelity National Financial",
        "FIS2",
        0,
        "FIS",
        0.537410,
        "The terminal quote already trades ex distribution. Only the remaining FIS leg is due.",
    )
    add(
        "19580a7e7998",
        "Valeant Pharmaceuticals International",
        "VRX",
        16.77,
        "VRX",
        1.7809,
        "Pre-merger dividend payable at last close, plus new Valeant shares.",
    )
    add("2a9bb9944232", "Pharmasset", "VRUS", 137.0)
    add("3f12cbd1b475", "LinkedIn", "LNKD", 196.0)
    add("8eb62ec1ae59", "Beckman Coulter", "BEC", 83.5)
    add("ebbf5e3bf3a4", "PeopleSoft", "PSFT2", 26.5)
    for t in ["866482eaa172", "ANDV"]:
        add(
            t,
            "Andeavor",
            "ANDV ANDV2",
            0.13 * 152.27,
            "MPC",
            0.87 * 1.87,
            "8-K reports approximately 87% stock for non-electing shares, residual cash. Fractional rounding ignored.",
        )
    add("ADT", "ADT", "ADT", 42.0)
    add("ARG", "Airgas", "ARG", 143.0)
    add("LSI", "LSI", "LSI", 11.15)
    add("CFN", "CareFusion", "CFN", 49.0, "BDX", 0.0777)
    add("LLL", "L3 Technologies", "LLL", 0.0, "LHX", 1.30)
    add(
        "FRX",
        "Forest Laboratories",
        "FRX2",
        26.04,
        "ACT",
        0.3306,
        "Standard consideration applies on non-election.",
    )
    add(
        "SUN",
        "Sunoco",
        "SUN2",
        25.0,
        "ETP",
        0.5245,
        "Standard mix of cash and ETP units.",
    )
    result = pd.DataFrame(reg)
    assert (
        set(need.index) == set(result.asset)
        and result.gross_recovery.between(0.9, 1.1).all()
    )
    result.to_csv(folder / "additional.csv", index=False, float_format="%.14g")
    pd.DataFrame(docs.values()).to_csv(folder / "evidence.csv", index=False)
    print(result[["asset", "gross_recovery"]].round(5).to_string(index=False))


if __name__ == "__main__":
    build()
