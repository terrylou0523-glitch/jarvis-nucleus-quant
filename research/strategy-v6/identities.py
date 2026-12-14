"""Economic issuers and share classes. No historical industry filling from current labels."""

import pandas as pd
from config import DATA

# Only link predecessor price paths where there is a tracked economic continuation.
# Fundamental data will continue to be joined by original ticker and period, separately.
RENAME = dict(
    BLL="BALL",
    ABC="COR",
    ADS="BFH",
    ANTM="ELV",
    BBT="TFC",
    BK="BNY",
    CBS="PARA_OLD",
    VIAC="PARA_OLD",
    PARA="PARA_OLD",
    CDAY="DAY",
    COG="CTRA",
    CTL="LUMN",
    DWDP="DD",
    FB="META",
    FBHS="FBIN",
    FI="FISV",
    FII="FHI",
    FLT="CPAY",
    GPS="GAP",
    HCP="DOC",
    HRS="LHX",
    JEC="J",
    KORS="CPRI",
    LB="BBWI",
    MMC="MRSH",
    MYL="VTRS",
    NLOK="GEN",
    PEAK="DOC",
    PKI="RVTY",
    PSKY="SKYD",
    RE="EG",
    SATS="ECHO",
    SYMC="GEN",
    TMK="GL",
    UTX="RTX",
    WLTW="WTW",
    BHGE="BKR",
    ARNC="HWM",
)
DUAL = {"GOOG": "GOOGL", "FOX": "FOXA", "NWS": "NWSA", "UA": "UAA", "DISCK": "DISCA"}
# Simultaneous legitimate bearers of a ticker must never be spliced.
CHANGES = {
    "AGN": ("2015-06-15", "UNRESOLVED_AGN"),
    "IR": ("2020-03-03", "TT"),
    "FOXA": ("2019-03-19", "FOXA_OLD"),
    "FOX": ("2019-03-19", "FOX_OLD"),
    "PSKY": ("2026-10-06", "SKYD"),
}


def membership():
    frame = pd.read_csv(DATA / "membership.csv", dtype=str).fillna(
        {"end_date": "2100-01-01"}
    )
    res = []
    for t, a, b in frame[["ticker", "start_date", "end_date"]].values:
        if b <= "2011-11-01":
            continue
        # The interval source duplicates Michael Kors / Capri for 32 months.
        # The ticker changed to CPRI on 2018-12-31. Do not count two issuers.
        if t == "KORS":
            b = "2018-12-31"
        if t == "CPRI":
            a = "2018-12-31"
        key = RENAME.get(t, t)
        if t in ("DELL", "SNDK", "DOW", "DD", "CEG") and b < "2018-01-01":
            key = t + "_OLD"
        if t in CHANGES and a < CHANGES[t][0] < b:
            day, early = CHANGES[t]
            res.append((t, a, day, early))
            a = day
            if t == "PSKY":
                t = "SKYD"
        res.append((t, a, b, key))
    df = pd.DataFrame(res, columns=["ticker", "start", "end", "asset"])
    df["issuer"] = df.asset.map(lambda x: DUAL.get(x, x).replace("FOX_OLD", "FOXA_OLD"))
    return df
