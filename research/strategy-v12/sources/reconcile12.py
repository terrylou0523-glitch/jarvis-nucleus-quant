"""Cross-check each name against the original time-specific security and quarter close."""

import re
from functools import lru_cache

import duckdb
import numpy as np
import pandas as pd
from rapidfuzz.fuzz import ratio
from sec12 import D


@lru_cache(None)
def normalize(s):
    s = str(s).upper().replace("&", " AND ")
    s = re.sub(r"[^A-Z0-9 ]", "", s)
    s = re.sub(r"\s+(?:CLASS|CL)\s*[A-Z]$", "", s.strip())
    s = re.sub(
        r"\b(?:CO|COMPANY|CORP|CORPORATION|THE|INC|INCORPORATED|PLC|LLC|LTD|LIMITED|CAPITAL|HO?LDGS|HOLDINGS|GROUP|GRP|US|NEW|AND|REIT|NV|OF|COM|INTERNATIONAL|INTL|USA|JERSEY|DE|MD|PA|CA|NY|DEL|FUND)\b",
        "",
        s,
    )
    return s.replace(" ", "")


def norm_name(s):
    v = re.sub(r"[^A-Za-z0-9 ]", " ", str(s).upper())
    v = re.sub(r"\s+", " ", v).strip()
    return re.sub(r"^[0-9] ", "", v)


def score(a, b):
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    if a.startswith(b) or b.startswith(a):
        if min(len(a), len(b)) >= 5:
            return max(0.85, ratio(a, b) / 100)
    return ratio(a, b) / 100


def initial():
    x = pd.read_csv(D / "fund.csv")
    x["n"] = x.index
    x["norm"] = x.name.map(normalize)
    a = duckdb.sql(f"select * from '{D}/possible.parquet'").df()
    a["f"] = a.n.map(x.norm)
    a["full"] = a.n.map(x.name).map(norm_name)
    a["adj"] = a.gap / a.n.map(x.price)
    sim = []
    for label in ("cn", "co", "issuer"):
        names = a[label].fillna("").map(normalize)
        s = np.fromiter(
            (score(f, v) for f, v in zip(a.f, names, strict=True)), dtype=float
        )
        ids = a[label].fillna("").map(norm_name)
        sim.append(
            np.maximum(
                s, [ratio(f, v) * 0.01 for f, v in zip(a.full, ids, strict=True)]
            )
        )
    a["sim"] = np.max(sim, axis=0)
    a["precise"] = a.gap <= np.maximum(0.0052, 510.0 / a.n.map(x.units))
    a["common"] = a.sh.isin([10, 11, 12, 18])
    a["ordinary"] = a.fraction.between(0.0004, 0.16)
    a["score"] = a.sim + 0.2 * a.precise + 0.15 * a.ordinary + 0.05 * a.common
    a = a.sort_values(
        ["n", "score", "gap", "id"], ascending=(True, False, True, True)
    ).drop_duplicates(["n", "id"])
    a["margin"] = a.score - a.groupby("n").score.shift(-1).fillna(0.0)
    first = a.drop_duplicates("n").set_index("n")
    cols = [
        "id",
        "d",
        "sh",
        "close",
        "fraction",
        "gap",
        "sym",
        "issuer",
        "cn",
        "co",
        "sim",
        "adj",
        "precise",
        "ordinary",
        "margin",
    ]
    result = x.join(first[cols])
    result["reason"] = np.where(
        (result.sim >= 0.72) & (result.margin >= 0.075) & result.ordinary.fillna(False),
        "issuer",
        "unconfirmed",
    )
    known = (
        result[result.reason.eq("issuer") & result.norm.str.len().ge(3)]
        .groupby("norm")
        .id.agg(["min", "max", "count"])
    )
    known = known[(known["min"] == known["max"]) & (known["count"] >= 2)]
    result["expected"] = result.norm.map(known["min"])
    market = duckdb.sql(
        f"select id,d,cast(dt::date as varchar) as ending,sym,price,shares,sh,issuer from '{D}/market.parquet'"
    ).df()
    market = market.set_index(["id", "ending"])
    for z in result[
        result.reason.eq("unconfirmed") & result.expected.notna()
    ].itertuples():
        key = (int(z.expected), z.asof)
        if key not in market.index:
            continue
        q = market.loc[key]
        if not isinstance(q, pd.Series):
            raise ValueError(key)
        gap = abs(abs(q.price) - z.price)
        if gap > max(z.price * 0.005, 520 / z.units, 0.05):
            continue
        if not (0.0 < z.units / (q.shares * 1000.0) < 0.16):
            continue
        i = z.n
        if z.id != z.expected:
            result.loc[i, ["cn", "co"]] = None
        result.loc[
            i,
            [
                "reason",
                "id",
                "d",
                "sh",
                "close",
                "fraction",
                "gap",
                "adj",
                "sym",
                "issuer",
            ],
        ] = [
            "stable",
            z.expected,
            q.d,
            q.sh,
            q.price,
            z.units / (q.shares * 1000),
            gap,
            gap / z.price,
            q.sym,
            q.issuer,
        ]
    return result, a, market


if __name__ == "__main__":
    r, a, m = initial()
    r.to_csv(D / "ids.csv", index=False)
    v = r[r.reason == "unconfirmed"]
    print(r.groupby("reason").size(), len(v), v.norm.nunique())
    print(
        "duplicates",
        len(
            r[r.reason != "unconfirmed"].loc[
                lambda x: x.duplicated(["asof", "id"], keep=False)
            ]
        ),
    )
    print(
        "large mismatches",
        len(r[(r.reason != "unconfirmed") & (r.id != r.expected) & r.expected.notna()]),
    )
    print(
        "unmatched by name",
        v.groupby(["name", "sym"], dropna=False)
        .size()
        .sort_values(ascending=False)
        .head(10),
    )
    v[
        [
            "n",
            "asof",
            "name",
            "price",
            "norm",
            "id",
            "expected",
            "sym",
            "issuer",
            "cn",
            "sim",
            "gap",
            "margin",
            "fraction",
        ]
    ].round(5).to_csv(D / "todo.csv", index=False)
