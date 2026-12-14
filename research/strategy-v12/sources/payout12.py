"""Post actual cash and quoted conversion values, starting from last nominal close."""

import json

import numpy as np
import pandas as pd
from vintage import BASE, IN, OUT


def build():
    reg = []
    sources = {}
    tape = np.load(IN / "vintage.npz")
    names = pd.read_csv(IN / "book.csv")
    days = tape["dates"].astype(str)
    stocks = tape["ids"]
    px = tape["raw"]
    jobs = pd.read_csv(OUT / "vintage/claims.csv")

    def add(issuer, filings, asset, cash, ratio=0.0, stock="", note=""):
        opening = jobs[jobs.asset == asset].iloc[0]
        end = opening.last_session
        day = opening.day
        name = int(names.loc[names.security.eq(asset), "id"].unique().item())
        j = np.searchsorted(stocks, name)
        h = np.searchsorted(days, end)
        assert days[h] == end and stocks[j] == name and px[h, j] > 0
        if stock:
            matches = names.loc[names.sym == stock, "id"].unique()
            buyer = int(matches.item())
            col = np.searchsorted(stocks, buyer)
            assert stocks[col] == buyer
            value = float(px[h + 1, col])
            assert np.isfinite(value) and value > 0
        else:
            value = 0.0
        documents = []
        for d in filings.split():
            url, date, size, digest = json.loads(
                (BASE / "releases/docs" / (d + ".json")).read_text()
            )
            public = pd.to_datetime(date, format="%Y%m%d").strftime("%Y-%m-%d")
            sources[d] = dict(key=d, url=url, public=public, sha256=digest, size=size)
            documents.append(public)
        assert max(documents) < day
        gross = (value * ratio + cash) / float(px[h, j])
        reg.append(
            dict(
                asset=asset,
                last_session=end,
                issuer=issuer,
                evidence="filings",
                evidence_by=max(documents),
                cash_usd=cash,
                stock=stock,
                ratio=ratio,
                quote_by=days[h + 1] if stock else "",
                gross_recovery=gross,
                release=day,
                source=filings,
                note=note,
            )
        )

    add("Equity Office Properties Trust", "EOP", "f00263c480ad", 55.50)
    add(
        "Caremark Rx",
        "CMX CVS",
        "e51a957c31b5",
        7.5,
        ratio=1.67,
        stock="CVS",
        note="Special cash dividend payable to holders at prior close.",
    )
    add(
        "Time Warner Cable",
        "TWC CHTR",
        "8e4d91df679c",
        100.0,
        ratio=0.5409 * 0.9042,
        stock="CHTR",
        note="Non-electing consideration, converted to new shares.",
    )
    add("Worldpay", "WP", "b518c61a560f", 11.0, ratio=0.9287, stock="FIS")
    add("Anadarko Petroleum", "APC", "81ee6dd79d62", 59.0, ratio=0.2934, stock="OXY")
    add("Total System Services", "TSS", "10974b60fff3", 0.0, ratio=0.8101, stock="GPN")
    result = pd.DataFrame(reg)
    assert result.gross_recovery.between(0.9, 1.1).all()
    result.to_csv(BASE / "additional.csv", index=False, float_format="%.14g")
    pd.DataFrame(sources.values()).to_csv(BASE / "evidence.csv", index=False)
    print(result[["issuer", "gross_recovery"]].round(5).to_string(index=False))


if __name__ == "__main__":
    build()
