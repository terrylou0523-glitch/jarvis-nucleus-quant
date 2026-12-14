"""Rank every contemporaneous constituent at month end. No portfolio performance here."""

import hashlib
import json
import os
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd
from evaluate import tag
from market import switches
from prep10 import read, unadjusted
from screen import price_rows
from tape import bills, history, index_trail, raw
from transfer import NPORT, SP, eligible_members, prices_to_returns

BASE = Path(__file__).resolve().parents[1]
IN = BASE / "in"
OUT = BASE / "out"
V10 = Path(os.getenv("V10_HOME", BASE.parent / "strategy-v10")).resolve()
V8 = Path(os.getenv("V8_HOME", BASE.parent / "strategy-v8-9")).resolve()
V6 = Path(os.getenv("V6_HOME", BASE.parent / "strategy-v6")).resolve()
NDX = "nasdaq"
US = "history"
START = {SP: 2012, NPORT: 2020, NDX: 2020, US: 1995}
INDEX = {SP: "SPY", NPORT: "VTI", NDX: "QQQ", US: "US"}


def quality(moves):
    # 90 observations have 89 returns. Centered x keeps identical starting scales irrelevant.
    assert moves.shape[0] == 89
    x = np.arange(90, dtype=float) - 44.5
    good = np.isfinite(moves).all(axis=0) & np.all(moves > -1, axis=0)
    scores = np.full(moves.shape[1], np.nan)
    if good.any():
        path = np.vstack(
            [
                np.zeros(good.sum()),
                np.log1p(moves[:, good].astype(float)).cumsum(axis=0),
            ]
        )
        path -= path.mean(axis=0)
        beta = (x @ path) / (x @ x)
        total = (path**2).sum(axis=0)
        r2 = np.divide(
            (x @ x) * beta * beta, total, out=np.zeros_like(total), where=total > 1e-18
        )
        scores[good] = np.where(
            beta > 1e-12, np.expm1(beta * 252.0) * np.clip(r2, 0.0, 1.0), np.nan
        )
    return scores


def rankings(changes, rawprice, distinct, cap=False, shares=None):
    # The integer key is a local stable rank tie-breaker; names sorted upstream.
    m = len(distinct)
    if not cap:
        rawvalue = np.ones(m)
        shares = np.divide(1.0, rawprice[-1], out=rawvalue, where=rawprice[-1] > 0)
    loc = np.arange(m)
    x, total = price_rows(
        loc, changes, rawprice[-20:], shares, cap_limit=500 if cap else m
    )
    z = x[["m63", "m126", "m252"]].rank(method="average", pct=True)
    x["M"] = z.mean(axis=1)
    keep = x.index.to_numpy()
    score = quality(changes[-89:, keep])
    hist = (
        np.isfinite(rawprice[-1, keep])
        if not cap
        else np.all(rawprice[-90:, keep] > 0, axis=0)
    )
    x["C"] = np.where(hist, score, np.nan)
    slate = {}
    for k in ("M", "C"):
        good = x[k].round(12).dropna().sort_values(ascending=False, kind="stable")
        slate[k] = [int(distinct[j]) for j in good.index[:24]]
    assert len(x) >= 50 and len(slate["M"]) == 24
    return slate, x, total


def us_ranks():
    old = Path.cwd()
    os.chdir(V8)
    years = []
    for year in range(1995, 2025):
        dates, symbols, r, prices, shares = history(year)
        m = dates.astype("datetime64[M]")
        month_ends = np.flatnonzero(
            (m[1:] != m[:-1])
            & (dates[1:].astype("datetime64[Y]").astype(int) + 1970 == year)
        )
        prev = json.loads((V8 / "in/cache/screen_0" / f"{year}.json").read_text())
        for entry, h in zip(prev, month_ends, strict=True):
            slate, x, total = rankings(
                r[h - 251 : h + 1], prices[h - 89 : h + 1], symbols, True, shares[h]
            )
            # Actual 18 of last 20 days rule checked by price_rows.
            assert (
                slate["M"] == entry["ranks"]["M500"]
                and entry["signal"] == str(dates[h])
                and total == entry["capitalized"]
            )
            years.append(
                dict(
                    signal=entry["signal"],
                    trade=entry["trade"],
                    bull=bool(entry["J"]),
                    capitalized=int(total),
                    eligible=len(x),
                    trend=int(x.C.count()),
                    **slate,
                )
            )
        if not year % 5:
            print("ranks", year, len(years), flush=True)
    os.chdir(old)
    (IN / "ranks.json").write_text(json.dumps(years))


def rolling(a, valid, n):
    z = pd.DataFrame(np.where(valid, a, np.nan))
    m = z.rolling(n, min_periods=n).mean().to_numpy()
    return (a > m) & valid, np.isfinite(m)


def wrap(key, dates, names, r, tradeable, bill_rates, indexes, points, adj):
    p = SimpleNamespace(
        universe=key,
        labels=names,
        days=dates.astype(str).tolist(),
        dates=dates,
        bills=bill_rates,
    )
    p.years = dates.astype("datetime64[Y]").astype(int) + 1970
    p.months = dates.astype("datetime64[M]").astype(int)
    p.ends = np.flatnonzero(np.r_[np.diff(p.months) > 0, True])
    p.begins = np.flatnonzero(np.r_[True, np.diff(p.months) > 0])
    p.incomplete = key != US
    p.ypos = {int(y): np.flatnonzero(p.years == y) for y in np.unique(p.years)}
    p.spy = len(names)
    p.labels = names + ["SPY"]
    spy = indexes["SPY"]
    p.tradeable = np.column_stack([tradeable, np.isfinite(spy)])
    p.returns = np.column_stack([r, np.r_[np.nan, spy[1:] / spy[:-1] - 1]])
    p.bench = indexes
    p.signals = points
    p.above = {}
    p.sufficient = {}
    for w in [50, 100]:
        p.above[w], p.sufficient[w] = rolling(adj, tradeable, w)
        # No trade during a suspension or based on a fresh partial window.
    for h, row in points.items():
        assert row["trade"] == p.days[h] and row["signal"] == p.days[h - 1]
        assert len(set(row["M"])) == 24 and len(set(row["C"])) == len(row["C"])
    stats = pd.DataFrame(
        [
            dict(
                signal=x["signal"],
                trade=x["trade"],
                bull=x["bull"],
                scope=x.get("scope", 500),
                eligible=x["eligible"],
                trend=x["trend"],
                digest=hashlib.sha256(
                    json.dumps(
                        [[p.labels[j] for j in x[k]] for k in ["M", "C"]]
                    ).encode()
                ).hexdigest(),
            )
            for x in points.values()
        ]
    )
    path = OUT / key
    path.mkdir(parents=True, exist_ok=True)
    stats.to_csv(path / "coverage.csv", index=False)
    print(
        "prepared",
        key,
        len(points),
        len(names),
        "eligible",
        stats.eligible.min(),
        stats.eligible.max(),
        flush=True,
    )
    return p


def domestic():
    old = Path.cwd()
    os.chdir(V8)
    rows = json.loads((IN / "ranks.json").read_text())
    names = np.array(sorted({t for row in rows for k in ["M", "C"] for t in row[k]}))
    blocks = []
    grids = []
    valid = []
    rf = []
    for y in range(1994, 2025):
        dates, ids, mkt, r, px, _ = raw(y)
        _, i, j = np.intersect1d(names, ids, return_indices=True, assume_unique=True)
        data = np.full((len(dates), len(names)), np.nan, dtype=np.float32)
        flags = np.zeros_like(data, dtype=bool)
        flags[:, i] = px[:, j] > 0
        data[:, i] = r[:, j]
        blocks.append(dates)
        grids.append(data)
        valid.append(flags)
        rf.append(mkt)
    dates = np.concatenate(blocks)
    cash = bills(dates)
    grids = np.concatenate(grids)
    ok = np.concatenate(valid)
    # Multiplicative price levels are used only for relative trailing means.
    adj = np.cumprod(1.0 + np.nan_to_num(grids.astype(float), nan=0.0), axis=0)
    do = {int(v): j for j, v in enumerate(names)}
    points = {}
    for row in rows:
        h = int(np.searchsorted(dates, np.datetime64(row["trade"])))
        points[h] = {**row, **{k: [do[j] for j in row[k]] for k in ["M", "C"]}}
    refs = {
        "US": np.cumprod(1 + np.concatenate(rf).astype(float)),
        "SPY": index_trail("SPY", dates),
        "QQQ": index_trail("QQQ", dates),
    }
    os.chdir(old)
    return wrap(US, dates, [tag(i) for i in names], grids, ok, cash, refs, points, adj)


def ndx_roster():
    h = pd.read_csv(V6 / "discover/u_history_nasdaq100.csv.dat").fillna(
        {"opt_out": "2100-01-01"}
    )
    h = h[h.opt_out > "2019-12-30"].copy()
    h.loc[h.symbol == "KHC", "opt_out"] = "2026-09-14"
    assert h.symbol.eq("KHC").sum() == 1
    w = pd.read_html(
        IN / "Historical_components_of_the_Nasdaq-100.html", flavor="lxml"
    )[0]
    d = pd.to_datetime(w.iloc[:, 0], format="mixed", errors="coerce")
    x = w[d >= "2020"]
    for f, n in [("opt_in", 1), ("opt_out", 3)]:
        reported = {
            ("FISV" if t == "FI" else t, str(d[i])[:10])
            for i, t in x.iloc[:, n].items()
            if pd.notna(t)
        }
        observed = {
            (r.symbol, getattr(r, f))
            for r in h.itertuples()
            if "2020-01-01" <= getattr(r, f) <= "2026-12-11"
        }
        assert observed == reported, (observed - reported, reported - observed)
    official = json.loads((IN / "nasdaq.dat").read_bytes())["data"]["data"]["rows"]
    assert {r["symbol"] for r in official} == set(h[h.opt_out > "2026-12-11"].symbol)
    g = h[["symbol", "opt_in", "opt_out"]].rename(
        columns={"symbol": "ticker", "opt_in": "start", "opt_out": "end"}
    )
    g["asset"] = g.ticker
    g.to_csv(OUT / "nasdaq_members.csv", index=False)
    return g


def transfer_panel(key):
    assert key in (SP, NPORT, NDX)
    from patch10 import issuers

    sp = issuers(pd.read_csv(V10 / "in/membership.csv"))
    book = pd.read_csv(V10 / "in/matched.csv")
    book["public"] = book.qd.map(
        pd.read_csv(V10 / "out/reports.csv").set_index("asof").public
    )
    if key == NDX:
        roster = ndx_roster()
    p = np.load(V10 / "in/resolved.npz")
    names = p["names"].tolist()
    days = p["dates"]
    dates = days.astype("datetime64[D]")
    adj = p["adj"]
    actual = p["close"]
    # Removal after the last pre-merger trade. The following padded row carried the old close.
    slot = names.index("WFM")
    adj[days > "2017-08-25", slot] = np.nan
    actual[days > "2017-08-25", slot] = np.nan
    if key == NDX:
        extra = sorted(set(roster.asset) - set(names) | {"CCEP"})
        for name in extra:
            # The two CCEP periods are separate. Only the modern issuer is eligible in this test.
            q = read(V6 / "in/ya" / (name + ".csv.gz"))
            s = unadjusted(q, "ya").reindex(days).to_numpy()
            v = q.adj_close.where(q.volume > 0).reindex(days).to_numpy()
            if name == "CCEP":
                slot = names.index(name)
                adj[:, slot] = v
                actual[:, slot] = s
            else:
                names.append(name)
                adj = np.column_stack([adj, v])
                actual = np.column_stack([actual, s])
    values, marks = prices_to_returns(adj)
    stock = (actual > 0) & (adj > 0)
    guard = switches(p["GSPC"])[0]
    points = {}
    missing = []
    col = {t: i for i, t in enumerate(names)}
    mo = dates.astype("datetime64[M]")
    sample = pd.read_csv(V10 / "out" / key / "coverage.csv") if key != NDX else None
    for j in 1 + np.flatnonzero(mo[1:] != mo[:-1]):
        if days[j] < str(START[key]):
            continue
        day = days[j - 1]
        if key == NDX:
            active = roster[(roster.start <= day) & (roster.end > day)]
            assert active.asset.is_unique and 100 <= len(active) <= 104, (
                day,
                len(active),
            )
        else:
            active, _, _ = eligible_members(day, sp, book, key)
        active = active.sort_values(["ticker", "asset"], ignore_index=True)
        ix = np.array([col[t] for t in active.asset])
        slate, x, _ = rankings(values[j - 252 : j, ix], actual[j - 20 : j, ix], ix)
        if key != NDX:
            q = sample[sample.signal == day].iloc[0]
            assert q.eligible == len(x) and q.bull == guard[j - 1]
        else:
            for i in set(range(len(ix))) - set(x.index):
                missing.append(
                    dict(
                        day=day,
                        asset=names[ix[i]],
                        quoted=bool(stock[j - 1, ix[i]]),
                        days=int(np.isfinite(values[j - 252 : j, ix[i]]).sum()),
                    )
                )
        points[int(j)] = dict(
            signal=day,
            trade=days[j],
            bull=bool(guard[j - 1]),
            scope=len(ix),
            eligible=len(x),
            trend=int(x.C.count()),
            **slate,
        )
    if key == NDX:
        pd.DataFrame(missing, columns=["day", "asset", "quoted", "days"]).to_csv(
            OUT / "nasdaq_gaps.csv", index=False
        )
    return wrap(
        key,
        dates,
        names,
        marks,
        stock,
        p["bills"],
        {k: p[k] for k in ["SPY", "VTI", "QQQ"]},
        points,
        adj,
    )


def panel(key):
    return domestic() if key == US else transfer_panel(key)


if __name__ == "__main__":
    for key in (SP, NPORT, NDX):
        panel(key)
    us_ranks()
    panel(US)
