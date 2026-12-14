"""Freeze the eligible date range and contiguous daily prices for the two transfer universes.

Never forward-fill for qualification, ranking or fills. A position that survives
a halt will receive the change since its last genuine mark at the next print.
"""

import json
import os
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parents[1]
DATA = HERE / "in"
V6 = Path(os.environ.get("V6_HOME", str(HERE.parent / "strategy-v6")))
V8 = Path(os.environ.get("V8_HOME", str(HERE.parent / "strategy-v8-9")))
OLD = V6 / "in"
START = "2010-01-01"
LAST = "2026-12-11"


def read(path):
    z = pd.read_csv(path)
    z.columns = z.columns.str.lower().str.replace(" ", "_")
    return z.drop_duplicates("date", keep=False).sort_values("date").set_index("date")


def unadjusted(z, kind):
    if kind == "ya":
        splits = z.split.where(z.split > 0, 1.0)
        return z.close * splits.iloc[::-1].cumprod().iloc[::-1].shift(
            -1, fill_value=1.0
        )
    return z.close


def donor(t, d):
    if t == "CTRA" and d < "2021-10-04":
        return "COG"
    if t == "DAY" and d < "2024-02-01":
        return "CDAY"
    if t == "PARA_OLD":
        return "CBS" if d < "2019-12-05" else "VIAC" if d < "2022-02-17" else "PARA"
    if t == "IAC_ORIG":
        return "IAC"
    return t


def addition(t, calendar):
    k = t + ".csv.gz"
    y = DATA / "quotes" / k
    if not y.is_file():
        y = OLD / "ya" / k
    f = DATA / "raw" / (donor(t, "") + ".csv.gz")
    if y.is_file() and t != "WOLF":
        z = read(y)
        kind = "ya"
    else:
        z = read(f)
        kind = "dolt"
    raw = unadjusted(z, kind)
    if t == "WOLF":
        z = z.loc[:"2025-09-26"]
    if t == "IAC":
        z = z.loc["2020-07-01":]
    if t == "IAC_ORIG":
        z = z.loc[:"2020-06-30"]
    z = z.loc[(z.volume > 0) & (z.adj_close > 0)]
    return (
        z.adj_close.reindex(calendar).to_numpy(),
        raw.reindex(calendar).to_numpy(),
        kind,
    )


def prep():
    from tape import rf_table

    base = np.load(OLD / "prices.npz")
    ds = base["dates"]
    j = np.searchsorted(ds, START)
    dates = ds[j:]
    assert dates[-1] == LAST and len(np.unique(dates)) == len(dates)
    m = base["values"][j:, :, 1].copy()
    n = base["names"].tolist()
    book = pd.read_csv(DATA / "matched.csv")
    assert book.test.all() and len(book) == 29 * 500
    assert not book.duplicated(["qd", "asset"]).any()
    sp = pd.read_csv(DATA / "membership.csv")
    wanted = sorted(set(book.asset) | set(sp.asset))
    symbols = np.array(wanted)
    q = np.full((len(dates), len(wanted)), np.nan)
    price = np.full_like(q, np.nan)
    quality = np.zeros(q.shape, dtype=np.uint8)
    origins = pd.read_csv(V6 / "out/files.csv")
    rows = []
    feed = json.loads((DATA / "dolt/june.json").read_bytes())["rows"]
    lookup = {r["act_symbol"]: float(r["close"]) for r in feed}
    for i, t in enumerate(wanted):
        adj = q[:, i]
        money = price[:, i]
        level = quality[:, i]
        if t in n:
            adj[:] = m[:, n.index(t)]
            # Price threshold first uses actual prints from the archived exchange tape.
            # Only apply a file after V6 approved it as a donor for this instrument.
            sources = origins[origins.asset == t]
            for kind in [
                "dolt",
                "extra",
                "ya",
                "old24",
                "old20",
                "nov18",
                "old18",
                "old17",
            ]:
                for r in sources[sources.source == kind].itertuples():
                    path = OLD / kind / (r.source_ticker + ".csv.gz")
                    zz = read(path)
                    u = unadjusted(zz, kind).reindex(dates).to_numpy()
                    ok = (u > 0) & np.isnan(money) & (adj > 0)
                    if r.source_ticker == "CTRA" and kind == "dolt":
                        ok &= dates >= "2021-10-04"
                    if r.source_ticker == "DAY":
                        ok &= dates >= "2024-02-01"
                    if r.source_ticker == "CDAY":
                        ok &= dates < "2024-02-01"
                    if r.source_ticker == "PARA" and kind == "dolt":
                        ok &= dates >= "2022-02-17"
                    money[ok] = u[ok]
                    level[ok] = {"dolt": 1, "extra": 1, "ya": 2}.get(kind, 3)
            alt = OLD / "dolt" / (t + ".csv.gz")
            if alt.exists() and t not in (
                "S",
                "DELL",
                "DOW",
                "SNDK",
                "DD",
                "CEG",
                "IR",
                "ANSS",
                "ALTR",
                "AGN",
                "FOX",
                "FOXA",
                "SKYD",
                "CTRA",
                "DAY",
                "EP",
                "FRC",
                "WBD",
                "CSRA",
                "BEAM",
                "GAS",
                "GGP",
                "HWM",
                "DOC",
                "PARA",
                "TT",
            ):
                z = read(alt).close.reindex(dates).to_numpy()
                # Use an unadjusted archive only when the tape confirms this security.
                overlap = (adj > 0) & (z > 0)
                dlog = np.diff(np.log(z[overlap] / adj[overlap]))
                if len(dlog) > 50 and np.median(abs(dlog)) < 0.002:
                    ok = overlap & (level != 1) & (abs(z / money - 1) < 0.005)
                    money[ok] = z[ok]
                    level[ok] = 1
            if t in lookup:
                h = np.searchsorted(dates, "2023-06-30")
                if (
                    np.isnan(adj[h])
                    and np.isfinite(adj[h - 1])
                    and np.isfinite(adj[h + 1])
                ):
                    assert level[h - 1] == 1 and level[h + 1] == 1
                    adj[h] = adj[h - 1] * lookup[t] / money[h - 1]
                    money[h] = lookup[t]
                    level[h] = 1
            if t in {"ATI", "CLF", "CTVA", "FHN", "FTI", "THC", "UNM"}:
                # These are the same shares after exiting the index. Restore their
                # source tail for N-PORT only, without back-filling index membership.
                tail, actual, src = addition(t, dates)
                assert src == "ya" and np.nanmax(abs(adj / tail - 1)) < 1e-6
                ok = (dates > dates[np.flatnonzero(adj > 0)[-1]]) & (tail > 0)
                adj[ok] = tail[ok]
                money[ok] = actual[ok]
                level[ok] = 2
            key = "base"
        else:
            adj[:], money[:], key = addition(t, dates)
            level[(money > 0) & (adj > 0)] = 2 if key == "ya" else 1
        money[~(adj > 0)] = np.nan
        good = np.flatnonzero(adj > 0)
        if len(good):
            assert np.all(np.isfinite(adj[good])) and not np.any(adj <= 0)
            assert (money[good] > 0).all(), (t, dates[good[~(money[good] > 0)]][:3])
            rows.append([t, key, dates[good[0]], dates[good[-1]], len(good)])
        if i % 250 == 0:
            print("prices", i, len(wanted), flush=True)
    pd.DataFrame(rows, columns=["asset", "source", "first", "last", "records"]).to_csv(
        DATA / "extents.csv", index=False
    )
    spy = m[:, n.index("SPY")]
    qqq = m[:, n.index("QQQ")]
    vti = read(DATA / "VTI.csv.gz").adj_close.reindex(dates).to_numpy()
    raw = read(V8 / "in/GSPC.csv").close
    fresh = read(DATA / "quotes/^GSPC.csv.gz").close
    common = raw.index.intersection(fresh.index)
    assert (
        len(common) > 1700
        and abs(raw.loc[common] / fresh.loc[common] - 1).max() < 0.0005
    )
    index = raw.combine_first(fresh).reindex(dates).to_numpy()
    assert np.isfinite(np.asarray([spy, qqq, vti, index])).all()
    before = (pd.to_datetime(dates).to_period("M") - 1).strftime("%Y%m")
    bills = rf_table().reindex(before).to_numpy(copy=True)
    # Only a previously observed short rate may pay interest. In December 2026
    # use November's last annual T-bill discount quote for the cash proxy.
    for key in set(before[~np.isfinite(bills)]):
        month = key[:4] + "-" + key[4:]
        rows = np.flatnonzero(before == key)
        assert rows[0] > 0 and dates[rows[0] - 1][:7] == month
        annual = base["bills"][j + rows[0] - 1]
        assert np.isfinite(annual) and -0.01 < annual < 0.25
        bills[rows] = annual / 252
        print("rate proxy", month, annual, len(rows), flush=True)
    assert np.isfinite(bills).all()
    np.savez_compressed(
        DATA / "prices10.npz",
        names=symbols,
        dates=dates,
        adj=q,
        close=price,
        quality=quality,
        SPY=spy,
        QQQ=qqq,
        VTI=vti,
        GSPC=index,
        bills=bills,
    )
    print("cells", len(dates), len(symbols), np.isfinite(q).sum())


if __name__ == "__main__":
    prep()
