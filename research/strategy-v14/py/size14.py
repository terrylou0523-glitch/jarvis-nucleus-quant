"""Screen all listed issues before any filters, then keep disjoint cap ranks."""

import hashlib
import json
import os
from contextlib import chdir
from pathlib import Path
from types import SimpleNamespace

import duckdb
import numpy as np
import pandas as pd
from evaluate import tag
from market import switches
from tape import bills, history, index_trail, raw

BASE = Path(__file__).resolve().parents[1]
D = BASE / "in"
OUT = BASE / "out"
V8 = Path(os.getenv("V8_HOME", BASE.parent / "strategy-v8-9")).resolve()
V13 = Path(os.getenv("V13_HOME", BASE.parent / "strategy-v13")).resolve()
RANGES = {"broad": (1, 2000), "large": (1, 500), "mid": (501, 2000)}
NAMES = ["P", "R"]


def frame(ids, r, p, shares):
    assert len(r) == 252 and len(p) == 20
    cap = np.abs(p[-1].astype(float)) * shares
    seen = np.flatnonzero((cap > 0) & np.isfinite(cap))
    order = seen[np.lexsort((ids[seen], -cap[seen]))[:2000]]
    ok = np.isfinite(r[:, order]) & (r[:, order] > -1)
    basic = (
        (p[-1, order] >= 5)
        & ((p[:, order] > 0).sum(axis=0) >= 18)
        & (ok.sum(axis=0) >= 240)
        & ok[-126:].all(axis=0)
    )
    use = order[basic]
    a = np.log1p(np.nan_to_num(r[:, use].astype(float), nan=0.0))
    x = np.cumsum(a, axis=0)
    rel = np.exp(x - x[-1])
    m = a[-126:].sum(0)
    rem = m - np.maximum(a[-126:].max(0), 0.0)
    near = 1.0 / rel.max(0)
    eligible = (m > 0) & (rem > 0) & (rel[-200:].mean(0) < 1.0) & (near >= 0.85)
    df = pd.DataFrame(
        dict(cap_rank=np.flatnonzero(basic) + 1, P=m, R=rem, eligible=eligible),
        index=ids[use],
    )
    return df, len(seen), len(order)


def ranks(g, aliases):
    result = {}
    for field in NAMES:
        used = set()
        picks = []
        for i in (
            g.sort_index()[field]
            .round(12)
            .sort_values(ascending=False, kind="stable")
            .index
        ):
            company = aliases.get(i, -i)
            if company in used:
                continue
            used.add(company)
            picks.append(int(i))
            if len(picks) == 40:
                break
        result[field] = picks
    return result


def links():
    q = duckdb.connect(config={"threads": "2"})
    return q.sql(
        f"""select distinct lpermno::int as id,lpermco::int as firm, linkdt::int as start,coalesce(try_cast(linkenddt as int),20991231)as finish from read_parquet('{V8}/investigation/gvkey_permco_permno.pq') where lpermco>0 and linktype in ('LC','LU','LS') and coalesce(try_cast(linkenddt as int),20991231)>=19941201"""
    ).df()


def dates():
    with chdir(V8):
        history_dates = np.concatenate([raw(y)[0] for y in range(1993, 2025)])
        trend = switches(index_trail("GSPC", history_dates))[0]
    return dict(zip(history_dates.astype(str), trend))


def prepare():
    cs = links()
    states = dates()
    results = {k: [] for k in RANGES}
    daily = {k: [] for k in RANGES}
    for y in range(1995, 2025):
        with chdir(V8):
            ds, ids, r, p, shares = history(y)
        day = ds.astype(str)
        positions = np.flatnonzero(
            (np.diff(ds.astype("datetime64[M]").astype(int)) > 0)
            & (ds[1:].astype("datetime64[Y]").astype(int) + 1970 == y)
        )
        assert len(positions) == 12 and min(positions) >= 251
        for h in positions:
            sig = str(day[h])
            trade = str(day[h + 1])
            at = int(sig.replace("-", ""))
            x, seen, slots = frame(
                ids, r[h - 251 : h + 1], p[h - 19 : h + 1], shares[h]
            )
            a = (
                cs[(cs.start <= at) & (cs.finish >= at)]
                .sort_values(["id", "start", "firm"])
                .drop_duplicates("id", keep="last")
            )
            group = dict(zip(a.id, a.firm))
            assert slots == 2000
            for k, (low, high) in RANGES.items():
                f = x[x.cap_rank.between(low, high)]
                z = f[f.eligible]
                picks = ranks(z, group)
                assert all(len(v) == len(set(v)) for v in picks.values())
                block = dict(signal=sig, trade=trade, bull=bool(states[sig]))
                daily[k].append(dict(**block, **picks))
                results[k].append(
                    dict(
                        **block,
                        listed=seen,
                        scope=high - low + 1,
                        priced=len(f),
                        eligible=len(z),
                        missing_group=int((~z.index.isin(group)).sum()),
                        ranked=len(picks["R"]),
                        digest=hashlib.sha256(json.dumps(picks).encode()).hexdigest(),
                    )
                )
        if y % 5 == 4:
            print(y, seen, results["broad"][-1]["eligible"], flush=True)
    for k in RANGES:
        (OUT / k).mkdir(parents=True, exist_ok=True)
        pd.DataFrame(results[k]).to_csv(OUT / k / "coverage.csv", index=False)
        (D / (k + ".json")).write_text(json.dumps(daily[k]))


def panel(k, signals=None):
    if signals is None:
        signals = json.loads((D / (k + ".json")).read_text())
    chosen = sorted({t for x in signals for n in NAMES for t in x[n]})
    names = [tag(i) for i in chosen]
    columns = {j: i for i, j in enumerate(chosen)}
    seen = []
    yields = []
    trade = []
    values = []
    with chdir(V8):
        # Retain a real prior session so the very first execution can be audited.
        for y in range(1994, 2025):
            ds, ids, vw, rs, px, _ = raw(y)
            _, i, j = np.intersect1d(
                chosen, ids, assume_unique=True, return_indices=True
            )
            z = np.full((len(ds), len(chosen)), np.nan, np.float32)
            ok = np.zeros(z.shape, dtype=bool)
            z[:, i] = rs[:, j]
            ok[:, i] = px[:, j] > 0
            seen.append(ds)
            yields.append(vw)
            trade.append(ok)
            values.append(z)
        calendar = np.concatenate(seen)
        spy = index_trail("SPY", calendar)
        interest = bills(calendar)
    us = np.cumprod(1.0 + np.concatenate(yields))
    p = SimpleNamespace(
        universe=k,
        dates=calendar,
        days=calendar.astype(str).tolist(),
        bills=interest,
        spy=len(chosen),
        labels=names + ["SPY"],
        bench={"US": us, "SPY": spy},
        signals={},
        incomplete=False,
    )
    p.tradeable = np.column_stack([np.concatenate(trade), np.isfinite(spy)])
    p.returns = np.column_stack(
        [np.concatenate(values), np.r_[np.nan, spy[1:] / spy[:-1] - 1]]
    )
    p.years = calendar.astype("datetime64[Y]").astype(int) + 1970
    p.months = calendar.astype("datetime64[M]").astype(int)
    p.ends = np.flatnonzero(np.r_[np.diff(p.months) > 0, True])
    p.begins = np.flatnonzero(np.r_[True, np.diff(p.months) > 0])
    p.ypos = {int(y): np.flatnonzero(p.years == y) for y in np.unique(p.years)}
    for h, r in zip(p.begins[p.years[p.begins] >= 1995], signals, strict=True):
        assert (
            r["trade"] == p.days[h]
            and r["signal"] < r["trade"]
            and h > 0
            and p.days[h - 1] == r["signal"]
        )
        p.signals[int(h)] = {
            **r,
            "monthly": True,
            "weekly": False,
            **{key: [columns[i] for i in r[key]] for key in NAMES},
        }
    return p


if __name__ == "__main__":
    prepare()
