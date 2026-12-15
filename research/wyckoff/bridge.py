"""Post-protocol stress run for exchange-wide holes, never the primary result."""

from argparse import ArgumentParser
from pathlib import Path

import numpy as np
import pandas as pd
from evaluate import PERIODS, period, summary, write
from study import paths, stocks


def repair(folder, dest):
    # Use the second frozen tape for exchange-wide missing dates only. If five
    # prior overlapping prints fail the same-instrument test, do not splice.
    main = np.load(folder / "main.npz")
    alt = np.load(folder / "replication.npz")
    a, b = main["bars"], alt["bars"]
    names, days, mask = main["names"], main["days"], main["member"]
    assert np.array_equal(days[: len(b)], alt["days"])
    assert np.array_equal(names, alt["names"])
    good, _ = paths(a)
    other, _ = paths(b)
    result = []
    for i in np.flatnonzero(~good[: len(b)].any(axis=1)):
        if i < 10:
            continue
        inserted = 0
        for j in np.flatnonzero(other[i]):
            refs = (
                np.flatnonzero(good[i - 10 : i, j] & other[i - 10 : i, j])[-5:] + i - 10
            )
            if len(refs) != 5:
                continue
            px = a[refs, j, 3] / b[refs, j, 3]
            volume = a[refs, j, 4] / b[refs, j, 4]
            if px.max() / px.min() > 1.005 or volume.max() / volume.min() > 1.10:
                continue
            a[i, j, :4] = b[i, j, :4] * px[-1]
            a[i, j, 4] = b[i, j, 4] * np.median(volume)
            inserted += int(mask[i, j])
        result.append({"date": days[i], "restored": inserted, "members": mask[i].sum()})
    write(result, dest, "bridge_dates")
    np.savez(folder / "bridge.npz", bars=a, names=names, days=days, member=mask)


def main():
    p = ArgumentParser()
    p.add_argument("cache", type=Path)
    p.add_argument("etfs", type=Path)
    p.add_argument("out", type=Path)
    args = p.parse_args()
    repair(args.cache, args.out)
    stocks(None, args.etfs, args.cache / "out", "bridge", args.cache)
    e = pd.read_csv(args.cache / "out/bridge_events.csv.gz")
    a = e[e.event == "SOS"]
    z = pd.read_csv(args.cache / "out/bridge_coverage.csv")
    rows = []
    for name in PERIODS:
        c = period(z, name)
        rows.append(
            dict(
                period=name,
                rate=c.eligible.sum() / c.members.sum(),
                zero=int((c.eligible == 0).sum()),
                **summary(period(a, name)),
            )
        )
    out = write(rows, args.out, "bridge")
    print(out[["period", "rate", "zero", "paired", "pair", "ci_lo", "ci_hi"]])


if __name__ == "__main__":
    main()
