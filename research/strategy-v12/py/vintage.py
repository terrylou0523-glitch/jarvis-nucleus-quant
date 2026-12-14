"""Reconstruct each historic schedule at its first eligible month-end. No P&L selection."""

import os
from contextlib import chdir
from pathlib import Path
from types import SimpleNamespace

import duckdb
import numpy as np
import pandas as pd
import quotes11
from evaluate import tag
from exits import MODELS, NOMINEES, evidence, simulate
from market import daily_guards
from quotes11 import US, rankings, wrap
from tape import bills, index_trail

BASE = Path(__file__).resolve().parents[1]
IN = BASE / "in"
OUT = BASE / "out"
V8 = Path(os.getenv("V8_HOME", BASE.parent / "strategy-v8-9"))
V10 = Path(os.getenv("V10_HOME", BASE.parent / "strategy-v10"))
V11 = Path(os.getenv("V11_HOME", BASE.parent / "strategy-v11"))
TAPE = Path(os.environ.get("TAPE", "tape.parquet")).resolve()
OTHER = Path(os.environ.get("OTHER_TYPES", "others.parquet")).resolve()


def build():
    book = pd.read_csv(IN / "book.csv")
    ids = np.unique(book.id.to_numpy(dtype=np.int32))
    conn = duckdb.connect(config={"threads": "2", "memory_limit": "710MB"})
    conn.register("needed", pd.DataFrame({"id": ids}))
    with chdir(V8):
        dp = conn.sql(
            f"""select distinct d from '{TAPE}' where d between '2003-11-01' and '2019-12-31' order by d"""
        ).df()
        dates = dp.d.to_numpy("datetime64[D]")
        interest = bills(dates)
        isbull = daily_guards(dates)["D"]
        spy = index_trail("SPY", dates)
        vti = (
            pd.read_csv(IN / "VTI.csv.gz", index_col="date")
            .adj_close.reindex(dates.astype(str))
            .to_numpy()
        )
        assert np.isfinite(vti[dates >= np.datetime64("2004-01-02")]).all()
    data = conn.sql(
        f"""select t.id,t.d,t.ret,t.price from (select id,d,ret,price from '{TAPE}' union all select id,d,ret,price from '{OTHER}') t inner join needed using (id) where d between '2003-11-01' and '2019-12-31' """
    ).df()
    h = np.searchsorted(dates, data.d.to_numpy("datetime64[D]"))
    j = np.searchsorted(ids, data.id)
    assert np.bincount(h * len(ids) + j).max() == 1
    moves, raw = np.full((2, len(dates), len(ids)), np.nan, dtype=np.float32)
    moves[h, j] = data.ret.to_numpy(dtype=np.float32)
    raw[h, j] = data.price.to_numpy(dtype=np.float32)
    assert np.nanmin(moves) > -1
    print("Rows and stocks", len(data), len(ids), flush=True)
    np.savez_compressed(
        IN / "vintage.npz",
        dates=dates,
        ids=ids,
        interest=interest,
        isbull=isbull,
        spy=spy,
        vti=vti,
        changes=moves,
        raw=raw,
    )


def release(report, signal):
    avail = report[report.public < signal]
    if avail.empty:
        raise ValueError("No public stock schedule")
    return avail.sort_values(["asof", "public"]).iloc[-1]


def make(*, strict=False, edge=False):
    key = "strict" if strict else ("edge" if edge else "vintage")
    group = OUT / key
    group.mkdir(parents=True, exist_ok=True)
    q = np.load(IN / "vintage.npz")
    b = pd.read_csv(IN / "book.csv")
    reports = pd.read_csv(OUT / "reports.csv")
    dates, ids = q["dates"], q["ids"]
    raw, r = q["raw"], q["changes"]
    trade = raw > 0
    adjust = np.cumprod(1.0 + np.nan_to_num(r.astype(float), nan=0.0), axis=0)
    datestr = dates.astype(str)
    months = dates.astype("datetime64[M]")
    isbull = q["isbull"]
    checks = pd.read_csv(V11 / "out/history/coverage.csv").set_index("trade")
    rows = []
    points = {}
    for h in 1 + np.flatnonzero(months[:-1] != months[1:]):
        d = datestr[h]
        if d < "2005":
            continue
        sig = datestr[h - 1]
        rep = release(reports, sig)
        period = rep["asof"]
        assert rep.public < sig < d and period < rep.public
        items = b[b["asof"] == period].sort_values("id")
        assert len(items) == 500 and items.id.is_unique
        if strict:
            items = items[items.inside]
        if edge and rep.grouped > 0:
            # At most this many undisclosed holdings can reach the 500th named position.
            items = items[items["rank"] <= 500 - int(rep.grouped // rep.edge)]
        assert len(items) >= 420
        ix = np.searchsorted(ids, items.id.to_numpy())
        assert np.all(items.id.to_numpy() == ids[ix])
        eligible = trade[h - 1, ix].sum()
        daily = r[h - 252 : h, ix].copy()
        full = trade[h - 90 : h, ix].all(axis=0)
        # Compute the full momentum list, then require actual prices for all 90 trend closes.
        slate, frame, _ = rankings(daily, raw[h - 20 : h, ix], ix)
        good = (
            frame.loc[full[frame.index.to_numpy()], "C"]
            .dropna()
            .round(12)
            .sort_values(ascending=False, kind="stable")
        )
        slate["C"] = [int(ix[i]) for i in good.index[:24]]
        assert bool(isbull[h]) == bool(checks.loc[d, "bull"])
        row = dict(
            signal=sig,
            trade=d,
            bull=bool(isbull[h]),
            scope=500,
            eligible=len(frame),
            trend=len(good),
        )
        points[int(h)] = {**row, **slate}
        rows.append(
            dict(
                **row,
                asof=period,
                public=rep.public,
                screened=500,
                excluded_for_test=500 - len(ix),
                quoted=int(eligible),
                unquoted=len(ix) - int(eligible),
            )
        )
    assert len(points) == 180
    pd.DataFrame(rows).to_csv(group / "reports_used.csv", index=False)
    old = quotes11.OUT
    try:
        quotes11.OUT = group
        data = wrap(
            US,
            dates,
            [tag(i) for i in ids],
            r,
            trade,
            q["interest"],
            {"VTI": q["vti"], "SPY": q["spy"]},
            points,
            adjust,
        )
    finally:
        quotes11.OUT = old
    data.test = key
    data.ids = ids
    return data


def register12():
    notes = evidence(SimpleNamespace(universe=US))
    path = BASE / "additional.csv"
    if path.exists():
        for t in pd.read_csv(path).itertuples():
            notes[t.asset, t.last_session] = t
    return notes


def discover(p):
    book = register12()
    events = []
    for spec in MODELS:
        for first, last in [(2005, 2019), (2005, 2011), (2012, 2019)]:
            _, s = simulate(p, spec, first, last, 25, book)
            runs = [s]
            if spec.code in NOMINEES:
                runs.append(
                    simulate(p, spec, first, last, 25, book, fixed=s.orders, delay=1)[1]
                )
            for d, v in enumerate(runs):
                for event in v.receipts:
                    events.append(
                        dict(code=spec.code, delay=d, first=first, last=last, **event)
                    )
    z = pd.DataFrame(events)
    z.to_csv(OUT / p.test / "claims.csv", index=False)
    x = z[~z.verified].drop_duplicates(["asset", "last_session"])
    print(
        p.test, "payments", len(z), z.asset.nunique(), "unverified", len(x), flush=True
    )
    if len(x):
        print(
            x[["code", "day", "asset", "last_session"]].head(6).to_string(index=False),
            flush=True,
        )


if __name__ == "__main__":
    if not (IN / "vintage.npz").is_file():
        build()
    for args in ({}, {"strict": True}, {"edge": True}):
        discover(make(**args))
