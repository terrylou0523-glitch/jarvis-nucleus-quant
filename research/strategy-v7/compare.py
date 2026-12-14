"""Check all available adjusted return paths against independent permanent-ID tape."""

import sys

import duckdb
import numpy as np
import pandas as pd
from prepare import END, Prices, earlier


def identify(s):
    p = Prices(END)
    m = earlier().groupby("asset").agg(since=("since", "min"), end=("end", "max"))
    db = duckdb.connect(config={"threads": "2", "memory_limit": "900MB"})
    df = db.sql(
        f"select id,d,ret from '{s}' where d between '2003-01-02' and '2011-12-30' and ret is not null"
    ).fetchnumpy()
    ids, ids_inv = np.unique(df["id"], return_inverse=True)
    dates = p.dates.astype("datetime64[D]")
    ii = np.searchsorted(dates, df["d"])
    assert (dates[ii] == df["d"]).all()
    d = np.full((len(dates), len(ids)), np.nan, np.float32)
    d[ii, ids_inv] = df["ret"]
    sub = p.c[1:] / p.c[:-1] - 1
    stocks = np.vstack([np.full(len(p.names), np.nan), sub])
    summaries = []
    checks = []
    problems = []
    for y in range(2004, 2012):
        h = np.flatnonzero(p.year == y)
        ix = np.flatnonzero(np.isfinite(d[h]).sum(0) >= 45)

        def norm(a):
            a = np.nan_to_num(a.astype(np.float32), nan=0.0).clip(-0.1, 0.1)
            return a / np.maximum(np.sqrt((a * a).sum(0)), 1e-6)

        a = norm(stocks[h])
        b = norm(d[h][:, ix])
        sim = a.T @ b
        for j, t in enumerate(p.names):
            if t not in m.index:
                continue
            since, en = m.loc[t]
            if en < p.dates[h[0]] or (
                pd.Timestamp(since) - pd.Timedelta(days=380)
            ) > pd.Timestamp(p.dates[h[-1]]):
                continue
            r = stocks[h, j]
            N = np.isfinite(r).sum()
            if N < 45:
                continue
            k = sim[j].argmax()
            v = d[h, ix[k]]
            pid = ids[ix[k]]
            diff = abs(r - v)
            good = np.nansum(diff < 0.001)
            match = good / N
            summaries.append(
                (
                    y,
                    t,
                    int(pid),
                    round(float(sim[j, k]), 5),
                    int(N),
                    int(good),
                    round(float(match), 4),
                )
            )
            if match < 0.85:
                problems.append(
                    (y, t, int(pid), round(float(sim[j, k]), 4), int(N), int(good))
                )
                continue
            for hh in np.flatnonzero(diff > 0.02):
                i = h[hh]
                if p.dates[i] > en:
                    continue
                checks.append(
                    [
                        p.dates[i],
                        t,
                        pid,
                        r[hh],
                        float(v[hh]),
                        p.o[i, j] / p.c[i - 1, j] - 1,
                        p.c[i, j] / p.o[i, j] - 1,
                    ]
                )
        print("checked", y, len(problems), len(checks), flush=True)
    pd.DataFrame(
        summaries, columns=["year", "ticker", "id", "similarity", "n", "same", "rate"]
    ).to_csv("matches.csv", index=False)
    pd.DataFrame(
        problems, columns=["year", "ticker", "id", "similarity", "n", "same"]
    ).to_csv("problems.csv", index=False)
    pd.DataFrame(
        checks, columns=["date", "ticker", "id", "input", "alt", "gap", "intra"]
    ).to_csv("corrections.csv", index=False)


if __name__ == "__main__":
    identify(sys.argv[1])
