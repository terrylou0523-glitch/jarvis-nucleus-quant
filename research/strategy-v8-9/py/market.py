"""Read the locked ranks and map only actionable names to dense daily slots."""

import hashlib
import json
from math import isfinite

import numpy as np
import pandas as pd
from control import signals_dir
from tape import bills, index_trail, raw


def breadth_switch(prior, above):
    assert isfinite(above) and 0 <= above <= 1
    if above >= 0.55:
        return True
    if above <= 0.45:
        return False
    return prior


def read_months(start, stop, extra, version=8):
    w = False
    result = []
    for year in range(1970 if version == 8 else start, stop + 1):
        # The breadth path is purely price based and identical under longer accounting lags.
        path = signals_dir(version, extra if year >= start else 0) / f"{year}.json"
        rows = json.loads(path.read_text())
        assert len(rows) == 12
        for row in rows:
            w = breadth_switch(w, row["above"])
            row["W"] = w
            if year >= start:
                result.append(row)
    return result


class Tape:
    def __init__(self, start, stop, extra=0, version=8):
        self.version = version
        assert 1970 <= start <= stop <= 2024
        self.start = start
        self.stop = stop
        rows = read_months(start, stop, extra, version)
        self.rows = rows
        chosen = np.array(
            sorted({a for row in rows for ids in row["ranks"].values() for a in ids}),
            dtype="int32",
        )
        self.ids = chosen
        self.lookup = {int(name): i for i, name in enumerate(chosen)}
        # Reduce memory use only AFTER ranking the whole contemporaneous universe.
        sessions = []
        rates = []
        parts = []
        tradable = []
        for y in range(start, stop + 1):
            ds, names, vw, r, p, _ = raw(y)
            sessions.append(ds)
            rates.append(vw)
            target = np.zeros((len(ds), len(chosen)), dtype=bool)
            small = np.full(target.shape, np.nan, dtype=np.float32)
            _, i, j = np.intersect1d(
                chosen, names, return_indices=True, assume_unique=True
            )
            target[:, i] = p[:, j] > 0
            small[:, i] = r[:, j]
            parts.append(small)
            tradable.append(target)
        self.dates = np.concatenate(sessions)
        self.tradeable = np.concatenate(tradable)
        self.returns = np.concatenate(parts)
        self.market = np.concatenate(rates)
        self.bills = bills(self.dates)
        self.days = self.dates.astype(str).tolist()
        self.years = self.dates.astype("datetime64[Y]").astype(int) + 1970
        self.months = self.dates.astype("datetime64[M]").astype(int)
        self.begins = np.flatnonzero(np.r_[True, np.diff(self.months) > 0])
        self.ends = np.r_[self.begins[1:] - 1, len(self.days) - 1]
        self.signals = {}
        self.source = {}
        assert len(rows) == len(self.begins)
        for day, row in zip(self.begins, rows, strict=True):
            assert self.days[day] == row["trade"] and row["signal"] < row["trade"]
            if day > 0:
                assert row["signal"] == self.days[day - 1]
            self.signals[int(day)] = {
                **row,
                "ranks": {
                    k: [self.lookup[v] for v in names]
                    for k, names in row["ranks"].items()
                },
            }
        assert self.tradeable.shape == self.returns.shape
        assert (
            len(self.days) == len(set(self.days))
            and (np.diff(self.dates).astype(int) > 0).all()
        )
        self.ypos = {y: np.flatnonzero(self.years == y) for y in range(start, stop + 1)}

        if version == 9:
            self.guards = daily_guards(self.dates)
            assert all(self.guards["D"][i] == r["J"] for i, r in self.signals.items())

    def indicators(self, path):
        counts = []
        factors = []
        for z in self.rows:
            c = {
                k: z[k]
                for k in [
                    "signal",
                    "trade",
                    "J",
                    "W",
                    "above",
                    "population",
                    "capitalized",
                ]
            }
            c.update(z["counts"])
            c["feature_month"], c["institutional_month"] = z["reference"]
            c["rank_digest"] = hashlib.sha256(
                json.dumps(z["ranks"], sort_keys=True).encode()
            ).hexdigest()
            if self.version == 9:
                from adaptive import FACTORS

                c.pop("W")
                for size, w in z["learned"].items():
                    factors.append(
                        dict(
                            signal=z["signal"],
                            scope=size,
                            last_label=z["last_label"],
                            **dict(zip(FACTORS, w, strict=True)),
                        )
                    )
            counts.append(c)
        if factors:
            pd.DataFrame(factors).to_csv(
                path / "weights.csv", index=False, float_format="%.12g"
            )
        pd.DataFrame(counts).to_csv(
            path / "coverage.csv", index=False, float_format="%.12g"
        )

    def baseline(self, name, first, last):
        lo = self.ypos[first][0]
        hi = self.ypos[last][-1] + 1
        if name == "US":
            r = self.market[lo:hi].copy()
            r[0] = 0
            return r
        p = index_trail(name, self.dates[lo:hi])
        if not np.isfinite(p).all():
            return None
        return np.r_[0.0, p[1:] / p[:-1] - 1]


def switches(values):
    prices = pd.Series(values)
    ma = prices.rolling(200).mean().to_numpy()
    trend = (
        pd.Series(
            np.where(
                values > ma * 1.01, 1.0, np.where(values <= ma * 0.99, 0.0, np.nan)
            )
        )
        .ffill()
        .fillna(0)
        .to_numpy(dtype=bool)
    )
    emergency = values <= prices.rolling(21).max().to_numpy() * 0.94
    clear = (values > prices.rolling(50).mean().to_numpy()) & ~emergency
    brakes = (
        pd.Series(np.where(emergency, 1.0, np.where(clear, 0.0, np.nan)))
        .ffill()
        .fillna(0)
        .to_numpy(dtype=bool)
    )
    return trend, trend & ~brakes


def daily_guards(dates):
    from tape import index_values

    # Use the preceding completed session, including on the first date.
    p = index_values("GSPC").loc[: str(dates[-1])]
    loc = p.index.get_indexer(dates.astype(str)) - 1
    assert (loc >= 200).all() and (np.diff(loc) == 1).all()
    d, k = switches(p.to_numpy())
    return {"D": d[loc], "K": k[loc], "N": np.ones(len(dates), dtype=bool)}
