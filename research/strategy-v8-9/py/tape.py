"""One exchange calendar. A historical year is only opened when requested."""

import zipfile
from functools import lru_cache

import duckdb
import numpy as np
import pandas as pd
from control import FEATURES, INPUT


def read(query):
    with duckdb.connect(config={"threads": "2", "memory_limit": "700MB"}) as c:
        return c.sql(query).df()


@lru_cache(maxsize=3)
def raw(year):
    z = read(f"select * from 'in/daily/y={year}/*.parquet'")
    ds, days = np.unique(z.d.to_numpy(dtype="datetime64[D]"), return_inverse=True)
    names, ids = np.unique(z.id.to_numpy(dtype=np.int32), return_inverse=True)
    assert (names > 0).all() and (names < 200000).all()
    target = days * len(names) + ids
    assert np.bincount(target).max() == 1, (year, "duplicate security day")
    vw = z.groupby("d").vw
    assert (vw.max() == vw.min()).all() and not z.vw.isna().any()
    vals = [ds, names, vw.first().to_numpy(dtype=float)]
    for k in ["ret", "price", "shares"]:
        v = np.full((len(ds), len(names)), np.nan, dtype=np.float32)
        v[days, ids] = z[k].to_numpy(dtype=np.float32)
        vals.append(v)
    assert np.nanmin(vals[3]) > -1
    return tuple(vals)


@lru_cache(maxsize=3)
def external(year):
    x = read(f"select * from 'in/signals/y={year}/*.parquet'")
    assert not x.duplicated(["id", "ym"]).any()
    return {
        int(month): f.set_index("id")[FEATURES]
        .astype(float)
        .replace([np.inf, -np.inf], np.nan)
        for month, f in x.groupby("ym")
    }


def as_of(month, lag=0):
    assert int(lag) >= 0
    dt = pd.Period(month, "M")
    result = []
    sources = []
    for months_before, cols in [
        (1, [s for s in FEATURES if s != "DelBreadth"]),
        (3, ["DelBreadth"]),
    ]:
        at = dt - months_before - lag
        assert at < dt
        ym = 100 * at.year + at.month
        sources.append(ym)
        result.append(external(at.year)[ym][cols])
    return pd.concat(result, axis=1), sources


@lru_cache(maxsize=1)
def rf_table():
    with zipfile.ZipFile(INPUT / "ff.dat") as z:
        s = z.read(z.namelist()[0]).decode("latin-1")
    a = [l.split(",") for l in s.splitlines() if len(l) >= 8 and l[:8].isdigit()]
    v = pd.Series([float(r[4]) / 100 for r in a], index=[r[0][:6] for r in a])
    assert v.between(-0.005, 0.005).all()
    return v.groupby(level=0).mean()


@lru_cache(maxsize=4)
def index_values(name):
    z = pd.read_csv(INPUT / f"{name}.csv", index_col="date")
    assert z.index.is_unique and z.index.is_monotonic_increasing
    return z.close if name == "GSPC" else z.adj_close


def bills(dates):
    before = (pd.to_datetime(dates).to_period("M") - 1).strftime("%Y%m")
    rates = rf_table().reindex(before).to_numpy()
    assert np.isfinite(rates).all()
    return rates


def index_trail(name, dates):
    original = index_values(name)
    x = original.reindex(dates.astype(str))
    gaps = x.isna() & (x.index >= original.index[0])
    if gaps.any():
        raise ValueError((name, x.index[gaps].tolist()[:8]))
    return x.to_numpy(dtype=float)


def history(year):
    # Include just the warm-up before December's decision and its successors.
    years = [raw(y) for y in range(year - 2, year + 1)]
    names = np.unique(np.concatenate([p[1] for p in years]))
    times = np.concatenate([p[0] for p in years])
    vals = [
        np.full((len(times), len(names)), np.nan, dtype=np.float32) for _ in range(3)
    ]
    first = 0
    for block in years:
        j = np.searchsorted(names, block[1])
        h = len(block[0])
        for arr, value in zip(vals, block[3:]):
            arr[first : first + h, j] = value
        first += h
    assert np.all(times[1:] > times[:-1])
    return times, names, *vals
