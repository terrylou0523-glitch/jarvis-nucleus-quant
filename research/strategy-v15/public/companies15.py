"""Build identity links using the security disclosed that quarter, never a current portfolio."""

import json
import os
import re
from collections import defaultdict
from pathlib import Path

import duckdb
import pandas as pd
from months15 import BASE, D
from rapidfuzz.fuzz import ratio
from size14 import V8, V13

V6 = Path(os.getenv("V6_HOME", BASE.parent / "strategy-v6"))
FIX = {"15675D103": "CBRS", "G39104107": "GTES", "60744M106": "MBGL"}
CHANGE = {
    "FRCB": "FRC",
    "IR": "IR",
    "WTR": "WTRG",
    "PARA": "PARA_OLD",
    "FLT": "CPAY",
    "ANTM": "ELV",
    "ABC": "COR",
    "FI": "FISV",
    "BK": "BNY",
    "MMC": "MRSH",
    "FB": "META",
    "PSKY": "SKYD",
    "SATS": "ECHO",
    "RE": "EG",
    "FBHS": "FBIN",
    "BLL": "BALL",
    "SYMC": "GEN",
    "PEAK": "DOC",
    "NLOK": "GEN",
    "CTXS": "CTXS",
    "GPS": "GAP",
    "PKI": "RVTY",
    "CDAY": "DAY",
}


def normalized(a):
    return re.sub(
        "[^a-z0-9]",
        "",
        re.sub(
            r"\b(the|of|inc|incorporated|plc|holdings?|co|company|corp|corporation|com|ltd|class [ab]|limited|group|delaware|international|llc|reit|new)\b",
            "",
            a.lower(),
        ),
    )


def same(a, b):
    a, b = normalized(a), normalized(b)
    if not min(len(a), len(b)):
        return False
    return (min(len(a), len(b)) >= 3 and (a.startswith(b) or b.startswith(a))) or ratio(
        a, b
    ) >= 76


def combine():
    companies = pd.read_csv(D / "all_fund.csv.gz", keep_default_na=False)
    companies.loc[
        companies.name.eq("James Hardie Industries PLC") & companies.ticker.eq(""),
        "ticker",
    ] = "JHX"
    companies.ticker = companies.ticker.mask(
        companies.ticker.eq(""), companies.code.map(FIX).fillna("")
    )
    companies["asset"] = companies.ticker.replace(CHANGE)
    companies.loc[companies.code.eq("71943U104"), "asset"] = "DOC_OLD"
    companies.loc[companies.code.eq("27875T101"), "asset"] = "ECHO_OLD"
    companies.loc[companies.code.eq("44919P508"), "asset"] = "IAC_ORIG"
    current = json.loads((D / "sec_tickers.json").read_bytes())["data"]
    now = {t: (c, n) for c, n, t, *_ in current if t}
    historic = pd.read_csv(V13 / "in/issuer_checks.csv")
    prior = {
        r.asset: (r.cik, r.issuer)
        for r in historic.itertuples()
        if r.cik > 0 and pd.notna(r.issuer)
    }
    own = pd.read_csv(V13 / "out/transfer_issuers.csv", keep_default_na=False)
    multiple = {
        t: [(r.cik, r.min, r.max) for r in g.sort_values("min").itertuples()]
        for t, g in own.groupby("asset")
    }
    z = duckdb.connect(config={"memory_limit": "600MB", "threads": 2})
    x = z.sql(
        f"""select upper(CUSIP) as k,cik::int as cik,arg_max(company_name,last_date) as company,max(last_date) as d from read_parquet('{V8}/investigation/cik_names.pq') where length(CUSIP)=8 and cik>0 and last_date>=20150101 group by 1,2"""
    ).df()
    lookup = defaultdict(list)
    for row in x.itertuples():
        lookup[row.k].append((row.cik, row.company))
    ticker_history = defaultdict(list)
    for row in z.sql(
        f"""select CIK::int as cik,CoName as firm, Ticker as t from read_parquet('{V8}/investigation/cik_ticker.pq')where LTDate>='2021-01-01'"""
    ).fetchall():
        ticker_history[row[2]].append((row[0], row[1]))
    reviewed = {
        "23331A109": 882184,
        "26142V105": 1883685,
        "72348N109": 2082866,
        "30233Q108": 2115436,
        "69932A204": 2041610,
        "44891N208": 1800227,
        "114340102": 933974,
        "127097103": 858470,
        "15677J108": 1725057,
        "531229607": 1560385,
        "29109X106": 1897982,
        "92556H206": 813828,
        "934423104": 1437107,
    }
    results = []
    for row in companies.itertuples():
        a, t, n = row.asset, row.ticker, row.name
        source = ""
        cik = 0
        issuer = ""
        for key, b in [
            ("axis", lookup.get(row.code[:8], [])),
            ("history", ticker_history.get(t, [])),
            ("prior", [prior.get(a)]),
            ("registry", [now.get(a) or now.get(t)]),
        ]:
            match = [p for p in b if p and (same(n, p[1]) or same(row.title, p[1]))]
            if len(match) == 1:
                cik, issuer = match[0]
                source = key
                break
        series = multiple.get(a, [])
        active = [k for k, i, e in series if i <= row.asof <= e]
        if (
            len(active) == 1
            and a
            and (a in prior or row.n <= 500)
            and (cik == 0 or active[0] == cik)
        ):
            cik = active[0]
            source = "dated"
        if not cik and a in prior and row.n <= 500:
            cik, issuer = prior[a]
            source = "audited"
        if a == "BG" and row.asof < "2023-11-01":
            cik = 1144519
            source = "dated"
        if row.code in reviewed:
            cik = reviewed[row.code]
            source = "identity"
        results.append((int(cik), source, issuer))
    companies[["cik", "via", "issuer"]] = pd.DataFrame(results)
    companies.to_csv(
        D / "universe.csv.gz", index=False, compression={"method": "gzip", "mtime": 0}
    )
    k = companies[(companies.n <= 750) & companies.cik.eq(0)].drop_duplicates("code")
    print("missing", len(k), len(companies[companies.cik > 0]), len(companies))
    print(k[["asset", "name", "n"]].head(35).to_string(index=False))


if __name__ == "__main__":
    combine()
