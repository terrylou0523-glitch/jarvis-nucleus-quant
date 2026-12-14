"""Build a vendor-price-free, evidenced register for every extinguished line in the transfer."""

import numpy as np
import pandas as pd
from prep10 import DATA, HERE, OLD, V6, V8


def build():
    n = np.load(DATA / "resolved.npz")
    labels = n["names"].tolist()
    days = n["dates"].tolist()
    close = n["close"]
    m = pd.concat(
        [
            pd.read_csv(HERE / "out" / name / "due.csv", dtype=str)
            for name in ["sp500", "vanguard"]
        ]
    ).drop_duplicates(["asset", "day", "last"])
    assert m.asset.is_unique
    receipts = pd.read_csv(V8 / "settlement/register.csv")
    sec = pd.read_csv(V8 / "settlement/evidence.csv")
    refs = pd.read_csv(HERE / "out/repair.csv").set_index("asset").security.to_dict()
    base = pd.concat(
        [pd.read_csv(OLD / f"settlements_{d}.csv") for d in ["training", "validation"]]
    )
    attempts = pd.read_csv(
        V6 / "mergers/download.csv", header=None, names=["key", "url", "sha"]
    )
    rows = []
    for r in m.sort_values(["last", "asset"]).itertuples():
        t = r.asset
        label = refs.get(t, "")
        match = receipts[
            (receipts.security == label) & (receipts.last_session == r.last)
        ]
        last = float(close[days.index(r.last), labels.index(t)])
        if len(match):
            a = match.iloc[0]
            assert a.evidence == "filings" and a["release"] == r.day
            sources = sec[sec.security == label]
            assert len(sources) == 1 and sources.filed.max() == a.evidence_by
            gross = a.gross_recovery
            cash = a.cash_usd
            ratio = a.ratio
            stock = a.stock
            when = a.quote_by
            filedate = a.evidence_by
            method = "v8"
            url = sources.url.iat[0]
            sha = sources.sha256.iat[0]
            if ratio:
                k = {"ACE": "CB", "UTX": "RTX"}.get(stock, stock)
                mark = close[days.index(when), labels.index(k)]
                assert abs((cash + ratio * mark) / last - gross) < 2e-6, (
                    t,
                    when,
                    cash,
                    ratio,
                    mark,
                    last,
                    gross,
                )
            else:
                assert abs(cash / last - gross) < 2e-6
        else:
            b = base[(base.asset == t) & (base["last"] == r.last)]
            assert len(b) == 1, t
            a = b.iloc[0]
            assert abs(a.prev_unadjusted - last) < 0.02
            method = "v6"
            url = a.source
            sources = attempts[attempts.url == url]
            assert len(sources) == 1
            filedate = sources.key.iat[0].split("_")[-2]
            sha = sources.sha.iat[0]
            cash = float(a.cash)
            ratio = a.ratio if a.ratio > 0 else 0.0
            stock = a.stock
            if ratio:
                assert t == "AGN"
                when = a.date
                mark = close[days.index(when), labels.index(stock)]
                assert abs(mark - 87.90) < 0.02
                gross = (cash + ratio * mark) / last
            else:
                when = ""
                gross = cash / last
        assert r.last <= filedate < r.day and len(sha) == 64
        if ratio:
            assert r.last < when < r.day
        rows.append(
            {
                "asset": t,
                "last_session": r.last,
                "day": r.day,
                "evidence": "filings",
                "evidence_by": filedate,
                "cash_usd": cash,
                "stock": stock,
                "ratio": ratio,
                "quote_by": when,
                "gross_recovery": gross,
                "origin": method,
                "url": url,
                "sha256": sha,
            }
        )
    x = pd.DataFrame(rows)
    x.to_csv(HERE / "terms.csv", index=False, float_format="%.12g")
    print(len(x), "receipts", x.origin.value_counts().to_dict())


if __name__ == "__main__":
    build()
