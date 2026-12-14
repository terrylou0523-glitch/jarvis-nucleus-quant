"""Supplementary raw price checks. Optional when local prices are available."""

import csv
import gzip
from collections import defaultdict
from pathlib import Path
import sys
import numpy as np

root = Path(sys.argv[1])
names = "XLB XLE XLF XLI XLK XLP XLU XLV XLY VNQ IYZ".split()


def quotes(ticker):
    with gzip.open(root / "prices" / (ticker + ".csv.gz"), "rt") as f:
        q = {
            r[0]: [float(r[1]), float(r[2]), float(r[3]) * float(r[4])]
            for r in list(csv.reader(f))[1:]
        }
    return q


def bars(t):
    q = quotes(t)
    return np.array([q.get(d, [np.nan] * 3) for d in dates])


def check_close(x, y):
    assert np.allclose(x, y, rtol=2e-9, atol=1e-11, equal_nan=True), (x, y)


def values(rows, key):
    return np.array([float(z[key]) if z[key] else np.nan for z in rows])


idx = quotes("SPY")
dates = sorted(idx)
spy = np.array([idx[d] for d in dates])
industries = np.array([bars(t)[:, 1] for t in names])
rank = np.empty_like(industries)
b = industries[:, 105:] / industries[:, :-105]
rank[:, 126:] = b[:, :-21].argsort(axis=0).argsort(axis=0) + 1
rets = (
    np.diff(industries, axis=1) / industries[:, :-1] - np.diff(spy[:, 1]) / spy[:-1, 1]
)
members = defaultdict(list)
with gzip.open(root / "final.csv.gz", "rt") as f:
    for z in csv.DictReader(f):
        members[z["ticker"]].append(z)
entries = {d[:7]: i for i, d in reversed(list(enumerate(dates)))}
for t, rows in sorted(members.items()):
    x = bars(t)
    k = np.array([entries[z["month"]] for z in rows])
    j = np.array([entries[z["exit"][:7]] for z in rows])
    assert all(
        z["entry"] == dates[i] and z["signal"] == dates[i - 1] and z["exit"] == dates[q]
        for z, i, q in zip(rows, k, j)
    )
    rr = np.where(np.isnan(x[k, 0]), 0, np.nan_to_num(x[j, 0] / x[k, 0]) - 1)
    check_close(rr, values(rows, "ret"))
    check_close(spy[j, 0] / spy[k, 0] - 1, values(rows, "spy"))
    for h in [5, 21, 63]:
        valid = k + h < len(dates)
        a = k[valid]
        check_close(
            x[a + h, 0] / x[a, 0] - spy[a + h, 0] / spy[a, 0],
            values(rows, "event" + str(h))[valid],
        )
        assert np.isnan(values(rows, "event" + str(h))[~valid]).all()
    k -= 1
    check_close(x[k - 21, 1] / x[k - 252, 1] - 1, values(rows, "mom"))
    check_close(
        np.array([np.mean(x[i - 19 : i + 1, 2]) for i in k]), values(rows, "adv")
    )
    t_days = k[:, None] - np.arange(126, 0, -1)
    r = (np.diff(x[:, 1]) / x[:-1, 1])[t_days]
    check_close(r.std(axis=1), values(rows, "volatility"))
    a = r - (np.diff(spy[:, 1]) / spy[:-1, 1])[t_days]
    b = rets[:, t_days]
    cov = np.mean(a * b, axis=-1) - np.mean(a, axis=-1) * np.mean(b, axis=-1)
    corr = cov / (a.std(axis=-1) * b.std(axis=-1))
    labels = np.array([names.index(z["industry"]) for z in rows])
    assert (labels == np.argmax(corr, axis=0)).all()
    check_close(corr.max(axis=0), values(rows, "correlation"))
    check_close(rank[labels, k], values(rows, "sector"))
print(
    "verified all price inputs and labels across",
    len(members),
    "tickers",
    sum(map(len, members.values())),
    "row-months",
)
