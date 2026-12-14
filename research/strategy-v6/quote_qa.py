"""Inspect prices and as-of source coverage without opening portfolio outcomes."""

import numpy as np
import pandas as pd
from config import DATA
from identities import membership
from prices import SOURCES, read_price


def qa():
    f = np.load(DATA / "prices.npz")
    names = list(f["names"])
    d = f["dates"]
    val = f["values"]
    src = f["source"]
    m = membership()
    symbols = m.groupby("asset").ticker.unique().to_dict()
    problems = []
    audit = []
    rows = []
    c = val[:, :, 1]
    start = np.searchsorted(d, "2011-12-01")
    end = np.flatnonzero(
        np.r_[
            np.array([x[:7] for x in d[:-1]]) != np.array([x[:7] for x in d[1:]]), False
        ]
    )
    end = end[end >= start]
    for t in names:
        if t not in symbols:
            continue
        i = names.index(t)
        active = m[m.asset == t]
        mask = np.zeros(len(d), bool)
        for j in active.itertuples():
            a, b = np.searchsorted(d, [j.start, j.end])
            mask[max(a, start) : b] = True
            q = end[(end >= a) & (end < b)]
            if len(q) == 0:
                continue
            z = np.isfinite(c[q, i])
            history = np.isfinite(c[q - 252, i])
            for day, got, prev, k in zip(d[q], z, history, src[q, i]):
                rows.append([day, j.ticker, t, j.end < "2099", got, prev, k])
        periods = np.flatnonzero(mask)
        if not len(periods):
            continue
        mask2 = mask.copy()
        for j in active.itertuples():
            a, b = np.searchsorted(d, [j.start, j.end])
            mask2[max(a - 252, start - 252) : b] = True
        aliases = list(dict.fromkeys([t.split("_")[0], *symbols[t]]))
        for k in ["old24", "old20", "old18", "old17", "dolt"]:
            for sym in aliases:
                p = DATA / k / (sym + ".csv.gz")
                if not p.exists():
                    continue
                v = read_price(p, k).reindex(d).to_numpy()
                both = (
                    mask2
                    & (src[:, i] != 1 + SOURCES.index(k))
                    & np.isfinite(c[:, i])
                    & np.isfinite(v[:, 1])
                )
                good = np.flatnonzero(both[1:] & both[:-1]) + 1
                if len(good) < 15:
                    continue
                a = c[good, i] / c[good - 1, i] - 1
                b = v[good, 1] / v[good - 1, 1] - 1
                diff = abs(a - b)
                cor = np.corrcoef(a, b)[0, 1]
                audit.append(
                    [
                        t,
                        sym,
                        k,
                        len(good),
                        round(cor, 4),
                        round(np.median(diff), 6),
                        round(np.max(diff), 5),
                        int((diff > 0.05).sum()),
                    ]
                )
                if np.median(diff) > 0.002:
                    continue
                for j in np.flatnonzero(diff > 0.10):
                    problems.append(
                        [
                            t,
                            d[good[j]],
                            sym,
                            k,
                            src[good[j], i],
                            round(a[j], 5),
                            round(b[j], 5),
                        ]
                    )
    pd.DataFrame(
        problems, columns="asset date alternate file source selected reference".split()
    ).to_csv("mismatch.csv", index=False)
    a = pd.DataFrame(
        audit, columns="asset alternate file n corr median worst large".split()
    )
    a.to_csv("overlap.csv", index=False)
    r = pd.DataFrame(rows, columns="date ticker asset former quoted lag source".split())
    print(
        "coverage",
        r.groupby(r.date.str[:4])[["quoted", "lag"]].mean().round(4).T.to_string(),
    )
    r.to_csv("price_coverage.csv", index=False)
    print(
        "miss",
        r[~r.quoted].groupby("ticker").size().sort_values(ascending=False).to_dict(),
    )
    print(
        "weak agreement",
        a[(a["median"] > 0.002) & (a.n >= 50) & (a.asset == a.alternate)]
        .groupby("file")
        .asset.apply(list)
        .to_dict(),
    )
    print("mismatches", len(problems))


if __name__ == "__main__":
    qa()
