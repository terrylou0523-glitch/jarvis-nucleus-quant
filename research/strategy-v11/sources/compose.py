"""Compose additions from the internal price inventory and SEC filing receipts. No raw price export."""

import json
from pathlib import Path

import numpy as np
import pandas as pd
from quotes11 import BASE, V6, V10

A = Path(__file__).resolve().parent
hist = pd.read_csv(A / "details.csv").set_index("id")
obs = pd.read_csv(A / "buyer.csv").set_index("ticker")
tape = np.load(V10 / "in/resolved.npz")
events = []
audit = {}


def enter(asset, issuer, files, cash=0, stock="", ratio=0, *, note="", missing=False):
    if isinstance(asset, int):
        row = hist.loc[asset]
        universe = "history"
        key = row.security
        end = row.last_d
        release = row.finish
        price = row.last_price
    else:
        universe = "sp500"
        key = asset
        i = tape["names"].tolist().index(asset)
        m = tape["close"][:, i]
        h = np.flatnonzero(m > 0)[-1]
        if key == "WFM":
            h = tape["dates"].tolist().index("2017-08-25")
        end = tape["dates"][h]
        release = tape["dates"][h + 20]
        price = m[h]
    quote_by = ""
    value = 0.0
    if stock in ("AMD", "AZN"):
        series = pd.read_csv(V6 / "in/dolt" / (stock + ".csv.gz"))
        q = series[(series.date > end) & (series.volume > 0)].iloc[0]
        quote_by, value = q.date, q.close
    elif stock:
        q = obs.loc[stock]
        quote_by, value = q.d, q.price
    dates = []
    for fil in files.split():
        url, day, nbytes, sha = json.loads((A / "docs" / (fil + ".json")).read_text())
        d = pd.to_datetime(day, format="%Y%m%d").strftime("%Y-%m-%d")
        dates.append(d)
        audit[fil] = dict(document=fil, filed=d, bytes=nbytes, sha256=sha, url=url)
    latest = max(dates)
    assert price > 0 and latest < release and (not stock or end < quote_by < release)
    gross = np.nan if missing else (cash + value * ratio) / price
    events.append(
        dict(
            universe=universe,
            asset=key,
            issuer=issuer,
            last_session=end,
            evidence="incomplete" if missing else "filings",
            evidence_by=latest,
            ratio=ratio,
            stock=stock,
            cash_usd=cash,
            quote_by=quote_by,
            gross_recovery=gross,
            release=release,
            source=files,
            note=note,
        )
    )


enter(
    70471,
    "Chemical Waste Management",
    "104938_000244 104938_000019",
    note="Fraction of a convertible debt instrument. No verified executable market value.",
    missing=True,
)
enter(43342, "E-Systems", "82267_000914", 64.0)
enter(76635, "Duracell", "41499_005470", 0, "Gillette", 0.904)
enter(
    67571,
    "Green Tree Financial",
    "719241_000027",
    0,
    "Conseco",
    0.9165,
    note="Next close method differs from a contemporaneous implied delisting estimate.",
)
enter(
    83431,
    "Excite",
    "1020620_002679",
    0,
    "At Home",
    1.041902,
    note="Share count before the June 1999 split.",
)
enter(
    58393,
    "ReliaStar Financial",
    "841528_000331 841528_000579 841528_000608",
    54.0,
    note="Agreement and approval corroborated by Form 15 after closing.",
)
enter(65656, "Lafarge North America", "65656_006395 716783_002814", 85.50)
enter(23309, "Hilton Hotels", "23309_076613", 47.5)
enter(
    89431,
    "Hewitt Associates",
    "89431_222359",
    25.61,
    "Aon",
    0.6362,
    note="Default mixed consideration.",
)
enter(86525, "Concur Technologies", "86525_433565", 129.0)
for t in (13598, "KRFT"):
    enter(
        t,
        "Kraft Foods Group",
        "13598_244355",
        16.5,
        "Kraft Heinz",
        1.0,
        note="Special cash dividend plus one share. Last pre-dividend price.",
    )
enter(35051, "Pall", "35051_000588", 127.2)
for t in (77281, "WFM"):
    enter(t, "Whole Foods Market", "WFM", 42.0)
enter(18456, "Shockwave Medical", "18456_151730", 335.0)
enter("CSRA", "CSRA", "CSRA", 41.25)
enter("APC", "Anadarko Petroleum", "APC", 59.0, "OXY", 0.2934)
enter("TSS", "Total System Services", "TSS", 0, "GPN", 0.8101)
enter("SGEN", "Seagen", "SGEN", 229.0)
enter("XLNX", "Xilinx", "XLNX", 0, "AMD", 1.7234)
enter("ALXN", "Alexion", "ALXN", 60.0, "AZN", 2.1243)
out = pd.DataFrame(events).sort_values(["universe", "last_session"])
out.to_csv(BASE / "additional.csv", index=False, float_format="%.14g")
pd.DataFrame(list(audit.values())).sort_values(["filed", "document"]).to_csv(
    BASE / "evidence.csv", index=False
)
print(out[["issuer", "gross_recovery"]].round(5))
