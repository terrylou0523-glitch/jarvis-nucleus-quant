"""Older external monthly series. None enter the confirmatory tests or trading simulations."""

from pathlib import Path
import zipfile, io, hashlib
import pandas as pd
from study import inference, save


def industries(path):
    assert (
        hashlib.sha256(Path(path).read_bytes()).hexdigest()
        == "13935b0f6e099f8c37561e111a9c4c4e8658b9be53e52db540f96ff3c8c1522e"
    )
    with zipfile.ZipFile(path) as f:
        text = f.read(f.namelist()[0]).decode("latin1").replace("\r", "")
    table = (
        text.split("Average Value Weighted Returns -- Monthly", 1)[1]
        .strip()
        .split("\n\n")[0]
    )
    r = (
        pd.read_csv(
            io.StringIO(table),
            index_col=0,
            na_values=[-99.99, -999],
            skipinitialspace=True,
        )
        / 100
    )
    r.index = pd.to_datetime(r.index.astype(str), format="%Y%m").to_period("M")
    assert r.shape[1] == 49 and r.index.equals(
        pd.period_range(r.index.min(), r.index.max(), freq="M")
    )
    score = (
        (1 + r).shift(2).rolling(5, min_periods=5).apply(lambda x: x.prod(), raw=True)
    )
    rank = score.rank(axis=1, method="first", ascending=False)
    high = r.where(rank.le(10))
    low = r.where(rank.gt(39))
    x = pd.DataFrame(
        dict(
            high=high.mean(axis=1),
            low=low.mean(axis=1),
            count=score.count(axis=1),
            na=(high.count(axis=1) + low.count(axis=1) < 20),
        )
    ).loc["1970-01":"2013-12"]
    assert len(x) == 528 and (x["count"] == 49).all() and not x.na.any()
    x["spread"] = x.high - x.low
    return x.spread


def external_results():
    out = []

    def add(f, source, s):
        assert s.index.is_unique and s.index.is_monotonic_increasing
        lo, hi, _ = inference(s)
        years = s.groupby(s.index.year).mean()
        out.append(
            dict(
                factor=f,
                source=source,
                start=str(s.index[0]),
                end=str(s.index[-1]),
                n=len(s),
                spread=s.mean(),
                lo=lo,
                hi=hi,
                win_months=(s > 0).mean(),
                positive_years=(years > 0).sum(),
                years=len(years),
            )
        )

    x = pd.read_csv("french.csv", index_col="month")
    x.index = pd.PeriodIndex(x.index, freq="M")
    add("sector", "French49", x.spread)
    for f, source, after in [
        ("revision", "REV6", 1997),
        ("sector", "IndMom", 2000),
        ("flow", "DelBreadth", 2003),
    ]:
        d = pd.read_csv(
            "external/bundle/" + source.lower() + ".csv",
            index_col="date",
            parse_dates=["date"],
        )
        d.index = d.index.to_period("M")
        assert d.index.max() == pd.Period("2013-12")
        for col in ("ew", "vw"):
            add(f, source + " " + col.upper(), d[col])
            add(
                f,
                source + " " + col.upper() + " " + str(after) + "+",
                d[col][d.index.year >= after],
            )
    return pd.DataFrame(out)


if __name__ == "__main__":
    if not Path("french.csv").exists():
        industries("49.zip").to_csv("french.csv", index_label="month")
    res = external_results()
    save({"external": res}, "results")
    print(res.to_string(index=False))
