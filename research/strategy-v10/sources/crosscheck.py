from functools import lru_cache

from rawroster import Path, files, np, old, pd, roster, src


def parse_price(path, ya=False):
    z = pd.read_csv(path)
    z = z.drop_duplicates("date", keep=False).set_index("date").sort_index()
    if ya:
        splits = z.split.where(z.split > 0, 1.0)
        z["close"] = z.close * splits.iloc[::-1].cumprod().iloc[::-1].shift(
            -1, fill_value=1.0
        )
    return z


@lru_cache(maxsize=14)
def paths(t, asset):
    names = list(
        dict.fromkeys(
            [
                t,
                asset,
                "IAC" if asset == "IAC_ORIG" else asset,
                {"FRCB": "FRC", "MPT": "MPW"}.get(asset, asset),
            ]
        )
    )
    d = {}
    for n in names:
        f = Path("in/raw", n + ".csv.gz")
        if f.is_file():
            d["D" + n] = parse_price(f).close
    for o in {
        "DAY": ["CDAY"],
        "PARA_OLD": ["VIAC", "CBS"],
        "CTRA": ["COG"],
        "FRC": ["FRC"],
    }.get(asset, []):
        f = old / "dolt" / (o + ".csv.gz")
        if f.is_file():
            d["D" + o] = parse_price(f).close
    if asset == "NBL":
        d["A" + asset] = pd.read_csv(old / "old20" / "NBL.csv.gz", index_col="Date")[
            "Close"
        ]
    if asset == "CTXS":
        cash = (
            pd.read_csv(old / "settlements_validation.csv")
            .query('asset=="CTXS"')
            .iloc[0]
        )
        d["C" + asset] = pd.Series({cash.date: float(cash.cash)})
    for n in names:
        for f in files(n):
            d["Y" + n] = parse_price(f, True).close
    for n in names:
        f = old / "extra" / (n + ".csv.gz")
        if f.is_file():
            d["E" + n] = parse_price(f).close
    return d


def checkq():
    x = roster()
    daylist = src["dates"]
    res = []
    for (t, asset), g in x.groupby(["ticker", "asset"]):
        pt = paths(t, asset)
        for r in g.itertuples():
            dt = daylist[np.searchsorted(daylist, r.asof, side="right") - 1]
            d = {
                k: float(v.at[dt])
                for k, v in pt.items()
                if dt in v.index and v.at[dt] > 0
            }
            ok = [
                k
                for k, v in d.items()
                if abs(v - r.quote) <= max(0.015, r.quote * 0.0005)
            ]
            key = (
                ok[0] if ok else min(d, key=lambda k: abs(d[k] - r.quote)) if d else ""
            )
            v = d.get(key, np.nan)
            res.append(
                {
                    "t": t,
                    "asset": asset,
                    "name": r.name,
                    "dt": dt,
                    "qd": r.asof,
                    "key": key,
                    "test": bool(ok),
                    "fund": r.quote,
                    "price": v,
                    "gap": v / r.quote - 1,
                    "other": " ".join(k + " " + str(round(v, 2)) for k, v in d.items()),
                }
            )
    a = pd.DataFrame(res)
    a.to_csv("in/matched.csv", index=False)
    print(len(a), a.test.sum())
    b = a[~a.test]
    print(len(b), b.asset.nunique())
    print(
        b.groupby("asset")
        .agg({"t": "count", "dt": "min", "gap": "max", "other": "last"})
        .to_string()[:2400]
    )


if __name__ == "__main__":
    checkq()
