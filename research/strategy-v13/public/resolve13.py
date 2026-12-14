"""Asset and CIK reconciliation. A filing is not evidence of an earnings surprise."""

import json

import duckdb
import numpy as np
import pandas as pd
from evaluate import tag
from links13 import OUT, V12, D


def path_files():
    names = json.loads((D / "names.json").read_text())
    result = {}
    for key, x in names.items():
        for t in x["tickers"]:
            result.setdefault(t, []).append(int(key))
    return names, result


def resolve():
    db = duckdb.connect(config={"threads": "2", "memory_limit": "640MB"})
    q = db.sql(f"from '{D}/dates.parquet'").df()
    raw = db.sql(
        f"""select cik::int as cik,accession,filed::date as filed,report::date as reported from read_csv('{D}/events.csv.gz',all_varchar=true) where filed::date-report::date between 0 and 7"""
    ).df()
    # Disambiguate holding companies, predecessors and co-registrants by issuer identity.
    security = {
        tag(v): int(v)
        for v in set(pd.read_csv(D / "references.csv").id)
        | set(pd.read_csv(V12 / "in/book.csv").id)
    }
    principal = {
        security[h]: v
        for h, v in {
            "8e8275fcb0d5": 814184,
            "039d120faaa7": 1047862,
            "ec5eca5bdb03": 936340,
            "d109d027b230": 1467858,
            "05f84126d9c5": 1507934,
            "2235c9a4deb4": 77360,
            "098fe49e7d6d": 1004980,
            "19291acf9c4f": 1593538,
            "44f7bcee1621": 1109357,
            "f904f77d04ab": 922224,
            "e2ec849be263": 1004440,
            "40ca0472acc6": 1002910,
            "9185acd6080f": 60086,
            "844fe4541f19": 899689,
            "a9dd21fb5834": 53669,
            "fcdf54376bdc": 1048911,
            "63eef828a567": 1032033,
            "e906df1c70d7": 815097,
            "29d318554095": 909954,
            "70b531b1f785": 899881,
            "4f701b749417": 922864,
            "3f737281170a": 899866,
            "3044d2b00158": 3570,
            "9e4423369674": 1067701,
            "5073d47596f3": 1039101,
            "14d78e6ef49c": 1032208,
            "08c11472d97f": 1115222,
            "1d07f9c8921b": 1124198,
            "66b5ddc15db3": 1301063,
            "6a9614d08ec4": 1402436,
        }.items()
    }
    mask = q.id.map(principal)
    keep = (q.cik.eq(mask) | mask.isna()) & ~(
        (q.id == security["dc1a76b10f41"]) & (q.cik == 1792044)
    )
    keep &= ~(
        (q.id == security["afbcf51fd2c0"])
        & (q.cik == 906347)
        & (q.filed >= "2005-03-01")
    )
    q = q.loc[keep, ["id", "cik", "accession", "filed", "reported"]]
    # Names that split across company names in the crosswalk. Use only the verified issuer.
    supplements = {
        security[h]: v
        for h, v in {
            "aa39196e2e21": [789073],
            "e1cc2d5aece4": [829750, 1304994],
            "4d44ef36dde4": [1571996],
            "654d1c509c63": [46640],
            "25d39922e7ce": [739708],
            "e75fbbf9a863": [310158],
            "d8c7c43f7269": [1001039, 1744489],
            "0c9d173ddfa8": [350797],
            "ba2aee21510a": [38079],
            "5a7d4873d9c3": [47288],
            "0e991328f5a3": [91419],
            "0b704c0835a9": [84129],
            "d266bb638766": [101844],
            "fc2dd47e3177": [870517],
            "24b51d865d36": [877357],
            "f73ed7a77ee0": [848865],
            "3fd2b8a8a74a": [882184],
            "e09917ebd641": [911935],
            "011ab22727af": [1006240],
            "971b0f5e5489": [1135017],
            "2270e595c0b1": [1255474],
            "1f3f63b7cda1": [1270400],
            "8e4d91df679c": [1377013],
            "7315b97c1cd0": [1418135],
            "b0c02fbe7a66": [91142],
            "9a6f7d3ed3df": [109198],
            "93b9701fdbde": [912615],
            "f6516e6e309f": [1560385],
            "c30bafa7900f": [34088],
        }.items()
    }
    scopes = pd.read_csv(D / "company.csv")
    added = []
    for key, src in supplements.items():
        rows = raw[raw.cik.isin(src)].copy()
        if len(scopes[scopes.id == key]):
            active = np.zeros(len(rows), dtype=bool)
            period = rows.filed.dt.strftime("%Y%m%d").astype(int)
            for s in scopes[scopes.id == key].itertuples():
                active |= period.between(s.start, s.finish).to_numpy()
            rows = rows[active]
        if key == security["4d44ef36dde4"]:
            rows = rows[rows.filed.between("2016-09-07", "2018-12-28")]
        if key == security["e75fbbf9a863"]:
            rows = rows[rows.filed < "2009-11-03"]
        if key == security["7315b97c1cd0"]:
            rows = rows[rows.filed < "2018-07-10"]
        if key == security["654d1c509c63"]:
            rows = rows[rows.filed < "2013-06-08"]
        rows["id"] = key
        added.append(rows)
    q = pd.concat([q, *added], ignore_index=True)
    q = (
        q.sort_values(["id", "reported", "filed", "accession", "cik"])
        .drop_duplicates(["id", "accession"])
        .drop_duplicates(["id", "reported"])
    )
    # If items were updated, one event is attributed to one available reaction date.
    q = q.drop_duplicates(["id", "filed"], keep="last")
    vintage = pd.read_csv(V12 / "in/book.csv")
    past = q[(q.filed <= "2019-12-31") & q.id.isin(vintage.id)].copy()
    past["asset"] = past.id.map(tag)
    master = pd.read_csv(D / "issuer_checks.csv")
    manual = {
        "AABA": 1011006,
        "ATGE": 730464,
        "BLD": 1633931,
        "IAC_ORIG": 891103,
        "ITCI": 1567514,
        "KVUE": 1944048,
        "WYND": 1361658,
    }
    current = []
    authority = []
    linked = q[q.filed.ge("2010-01-01")]
    for row in master.itertuples():
        t = row.asset
        previous = linked[linked.id == row.old].copy()
        cik = manual.get(t, row.cik)
        if row.has_history:
            last = pd.Timestamp(row.hist_end)
            prev = (
                previous
                if last >= pd.Timestamp("2024-12-31")
                else previous[previous.filed <= last]
            )
            # A current ticker alone cannot extend an old, terminated security.
            if (
                last >= pd.Timestamp("2024-12-31")
                and cik > 0
                and t not in ("NAVI", "URBN")
            ):
                extra = raw[(raw.cik == cik) & (raw.filed > last)]
            else:
                extra = raw.iloc[:0]
            piece = pd.concat([prev, extra], ignore_index=True)
        else:
            piece = raw[(raw.cik == cik) & (raw.filed >= "2010-01-01")].copy()
            if t == "AABA":
                piece = piece[piece.filed < "2017-06-19"]
            if t == "IAC_ORIG":
                piece = piece[piece.filed < "2020-07-01"]
            if t == "WYND":
                piece = piece[piece.filed < "2018-06-01"]
            if t == "ATGE":
                piece = piece[piece.filed < "2012-10-02"]
            if t == "KVUE":
                piece = piece[piece.filed >= "2023-05-01"]
        piece = (
            piece.sort_values(["reported", "filed", "accession"])
            .drop_duplicates("accession")
            .drop_duplicates("reported")
            .drop_duplicates("filed", keep="last")
            .copy()
        )
        piece["asset"] = t
        current.append(piece)
        authority.append(
            dict(
                asset=t,
                primary="dated"
                if row.has_history
                else "named"
                if t in manual
                else "issuer",
                records=len(piece),
                company_count=piece.cik.nunique(),
                identified=bool(len(piece)),
            )
        )
    recent = pd.concat(current, ignore_index=True)
    for label, frame in [("vintage", past), ("transfer", recent)]:
        cols = ["asset", "cik", "reported", "filed", "accession"]
        frame = frame[cols].sort_values(["asset", "filed"])
        assert (
            not frame.duplicated(["asset", "filed"]).any()
            and (frame.reported <= frame.filed).all()
        )
        frame.to_csv(
            D / (label + ".csv.gz"),
            index=False,
            compression={"method": "gzip", "mtime": 0},
        )
        print(
            label,
            len(frame),
            frame.asset.nunique(),
            frame.cik.nunique(),
            frame.accession.nunique(),
        )
        periods = frame.groupby(["asset", "cik"]).filed.agg(["min", "max", "size"])
        periods.to_csv(OUT / (label + "_issuers.csv"))
        records = frame.groupby(frame.filed.dt.year).agg(
            n=("accession", "size"),
            unique_docs=("accession", "nunique"),
            issuers=("cik", "nunique"),
            stocks=("asset", "nunique"),
        )
        records.to_csv(OUT / (label + "_years.csv"))
    pd.DataFrame(authority).to_csv(OUT / "transfer_links.csv", index=False)
    print("absent", " ".join(sorted(set(master.asset) - set(recent.asset))))
    print("Overlap", q.groupby(["id", "filed"]).size().max())


if __name__ == "__main__":
    resolve()
