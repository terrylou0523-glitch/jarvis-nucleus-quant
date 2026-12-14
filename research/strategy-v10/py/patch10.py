"""Verified daily series to complete retired lines and test source sensitivity.
Anonymous permanent IDs from a matching, locally prepared monthly crosswalk.
"""

import duckdb
import numpy as np
import pandas as pd
from evaluate import tag
from prep10 import DATA, HERE

EARLY = {
    "ANRZQ",
    "BMC",
    "BTUUQ",
    "CBE",
    "CEG_OLD",
    "CVH",
    "EP",
    "GR",
    "HNZ",
    "LIFE",
    "MHS",
    "MMI",
    "MOLX",
    "NVLS",
    "NYX",
    "PGN",
    "SUN",
    "TIE",
    "UNRESOLVED_AGN",
}
REP = {"CA", "LSI", "AMTD", "WOLF", "EVHC", "SBNY", "FRC", "SIVB", "DISCA"}
BRIDGES = {"CB": "2016-01-15", "JCI": "2016-09-06"}


def rescale(q, old, d, t):
    # Keep the initial aligned observation intact if an older session is unavailable.
    v = q.ret.to_numpy(float, copy=True)
    price = q.price.to_numpy(float, copy=True)
    idx = np.searchsorted(d, q.d.to_numpy(dtype="datetime64[D]"))
    assert np.all(d[idx] == q.d.to_numpy(dtype="datetime64[D]"))
    assert (np.diff(idx) > 0).all()
    bad = np.flatnonzero(~np.isfinite(v) | (v <= -1))
    if len(bad):
        assert all(h == 0 or idx[h] - idx[h - 1] > 1 for h in bad), (t, q.iloc[bad[:4]])
        for h in bad:
            if h > 0:
                v[h] = price[h] / price[h - 1] - 1
    v[0] = 0
    x = np.cumprod(1 + v)
    assert (x > 0).all()
    return idx, price, x


def reconciliation(complete=True):
    data = dict(np.load(DATA / "prices10.npz"))
    day = data["dates"]
    dates = day.astype("datetime64[D]")
    all_t = data["names"].tolist()
    refs = pd.read_csv(DATA / "verify10.csv")
    comp = duckdb.connect(config={"threads": 2, "memory_limit": "705MB"})
    z = comp.sql(f"select * from '{DATA / 'mapped10.parquet'}' order by id,d").df()
    series = {i: a for i, a in z.groupby("id")}
    audit = []
    extra = []
    for t, frame in refs.groupby("asset"):
        frame = frame.drop_duplicates("id")
        subset = frame[frame.agree]
        if t in EARLY | {"LSI", "AMTD"}:
            assert len(frame) == 1
            subset = frame
        if t == "EVHC":
            # AmSurg is the surviving share after 2016-12-01.
            subset = frame[frame.finish == "2018-10-10"]
        if not complete and t not in REP | set(BRIDGES):
            continue
        if len(subset) != 1:
            continue
        ident = int(subset.id.iat[0])
        h = all_t.index(t)
        original = data["adj"][:, h]
        raw = data["close"][:, h]
        source = data["quality"][:, h]
        ix, price, x = rescale(series[ident], original, dates, t)
        old = original.copy()
        if t in BRIDGES:
            former = frame[frame.finish < BRIDGES[t]]
            assert len(former) == 1
            other = former.id.iat[0]
            ids, money, value = rescale(series[other], old, dates, t + "_PRIOR")
            extra.append((t + "_PRIOR", ids, money, value))
            audit.append(
                (
                    t + "_PRIOR",
                    tag(other),
                    day[ids[0]],
                    day[ids[-1]],
                    len(ids),
                    len(ids),
                    "earlier_security",
                )
            )
        if t in EARLY | REP | {"AGN"} and t != "WOLF":
            # This is the entire retired line. No stale carried print or ticker reuse.
            original[:] = np.nan
            raw[:] = np.nan
            source[:] = 0
            basis = "retired"
        else:
            basis = "paired"
            if t in ["MWV", "FOX_OLD", "FOXA_OLD"]:
                mask = ix <= np.flatnonzero(old > 0)[-1]
                ix, price, x = ix[mask], price[mask], x[mask]
            if t == "WBD":
                original[: ix[0]] = np.nan
                raw[: ix[0]] = np.nan
                source[: ix[0]] = 0
            if (old[ix[-1] + 1 :] > 0).any():
                paired = np.flatnonzero(old[ix] > 0)
                if not len(paired):
                    continue
                a = paired[-1]
                assert a == len(ix) - 1, (t, day[ix[a]], day[ix[-1]])
                x = x * (old[ix[a]] / x[a])
            elif (old[: ix[0]] > 0).any() and old[ix[0]] > 0:
                x = x * (old[ix[0]] / x[0])
        if (old[: ix[0]] > 0).any() and old[ix[0]] > 0:
            original[: ix[0]] *= x[0] / old[ix[0]]
        # A day with only a non-trade indicative mark is not a fill.
        original[ix[0] : ix[-1] + 1] = np.nan
        raw[ix[0] : ix[-1] + 1] = np.nan
        source[ix[0] : ix[-1] + 1] = 0
        if t == "IAC":
            take = day[ix] >= "2020-07-01"
            ix, price, x = ix[take], price[take], x[take]
        original[ix] = x
        raw[ix] = price
        source[ix] = 4
        diff = np.flatnonzero(abs(original[1:] / original[:-1] - 1) > 0.85) + 1
        original_diff = np.flatnonzero(abs(old[1:] / old[:-1] - 1) > 0.85) + 1
        if len(np.setdiff1d(diff, original_diff)):
            print("inspect", t, day[np.setdiff1d(diff, original_diff)])
        audit.append(
            (
                t,
                tag(ident),
                day[ix[0]],
                day[ix[-1]],
                len(ix),
                np.isnan(old[ix]).sum(),
                basis,
            )
        )
    for t, ix, raw, adj in extra:
        for label, values in [("close", raw), ("adj", adj), ("quality", 4)]:
            base = data[label]
            column = np.full(
                len(day), 0 if label == "quality" else np.nan, dtype=base.dtype
            )
            column[ix] = values
            data[label] = np.column_stack([base, column])
        all_t.append(t)
    data["names"] = np.asarray(all_t)
    assert set(all_t).issuperset({v + "_PRIOR" for v in BRIDGES})
    if not complete:
        for t in EARLY:
            h = all_t.index(t)
            data["adj"][:, h] = np.nan
            data["close"][:, h] = np.nan
            data["quality"][:, h] = 0
        out = DATA / "limited.npz"
    else:
        out = DATA / "resolved.npz"
        a = pd.DataFrame(
            audit,
            columns=["asset", "security", "start", "end", "records", "added", "source"],
        )
        assert EARLY.issubset(set(a.asset))
        a.to_csv(HERE / "out/repair.csv", index=False)
        print("archive", len(a), a.records.sum(), a.added.sum())
    np.savez_compressed(out, **data)


def issuers(sp):
    for t, first in BRIDGES.items():
        match = sp[sp.asset.eq(t)]
        assert len(match) == 1
        prior = match.copy()
        prior["end"] = first
        prior["asset"] = prior["issuer"] = t + "_PRIOR"
        sp.loc[match.index, "start"] = first
        sp = pd.concat([sp, prior], ignore_index=True)
    return sp


if __name__ == "__main__":
    for entire in [True, False]:
        reconciliation(entire)
