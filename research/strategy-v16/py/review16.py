"""Audit the published outputs offline, without raw prices or new downloads."""

import hashlib
from pathlib import Path

import numpy as np
import pandas as pd
from inputs16 import OUT, V15
from ui16 import update


def close(a, b):
    np.testing.assert_allclose(a, b, rtol=1e-8, atol=2e-9)


def csv(name):
    return pd.read_csv(OUT / name, keep_default_na=False, na_values=[""])


def paths():
    grid = csv("risk_grid.csv")
    assert len(grid) == 368
    assert not grid.duplicated(
        ["scope", "period", "code", "bp", "lag", "recovery"]
    ).any()
    assert grid[grid.scope != "early"].unconfirmed.sum() == 0
    group = ["scope", "period", "code"]
    base = grid.query("bp==25 and lag==0 and recovery==.7").set_index(group)
    d = csv("risk_daily.csv.gz")
    assert len(base) == 88 and len(d) == 279440
    for key, s in d.groupby(group):
        row = base.loc[key]
        assert s.day.is_monotonic_increasing and s.day.is_unique
        x = s.nav.to_numpy()
        assert np.min(s.cash) > -1.0e-8 and (s.cash <= s.nav + 1.0e-8).all()
        ret = x / np.r_[1.0, x[:-1]] - 1
        assert len(s) == row.days
        close(s.fee, 0.0025 * s.turn)
        p = np.r_[1.0, s[["before", "nav"]].to_numpy().ravel()]
        dd = 1 - p / np.maximum.accumulate(p)
        years = (
            pd.Timestamp(s.day.iloc[-1]) - pd.Timestamp(s.day.iloc[0])
        ).days / 365.2425
        close(
            [
                row.cagr,
                row.drawdown,
                row.vol,
                row.worst_day,
                row.turnover,
                row.cash,
                row.total,
            ],
            [
                x[-1] ** (1 / years) - 1,
                dd.max(),
                ret.std(ddof=1) * np.sqrt(252),
                ret.min(),
                (s.turn / s.before).sum() / years,
                (s.cash / s.nav).mean(),
                x[-1] - 1,
            ],
        )
        if key[-1] == "B":
            raw = V15 / key[0] / (key[1] + "_equity.csv.gz")
            ref = pd.read_csv(raw)["P10_25" + ("_70" if key[0] == "early" else "")]
            close(ref.to_numpy(), x)
    windows = csv("risk_windows.csv.gz")
    assert (((windows.cagr >= 0.2) & (windows.drawdown < 0.4)) == windows.joint).all()
    for key, s in windows.groupby(group):
        row = base.loc[key]
        assert [len(s), int(s.joint.sum()), int(s.cagr.ge(0.2).sum())] == [
            row.windows,
            row.joint_3y,
            row.hits,
        ]
    orders = csv("risk_log.csv.gz")
    assert (orders.day > orders.signal).all() and orders.scale.between(0.25, 1.0).all()
    d = csv("reconcile.csv")
    assert d.scaled_error.max() < 1.0e-8 and d.multiplier_error.max() < 1.0e-7
    assert d.multiplier_checks.sum() == 5999
    c = csv("crash_attribution.csv")
    for key, s in c.groupby("code"):
        close(s.contribution.sum(), s.overall.iloc[0])
    assert not csv("risk_gates.csv").pass_all.any()


def events(extra=False):
    d = csv("extra_events.csv" if extra else "events.csv.gz")
    keys = ["symbol", "onset"]
    assert (
        d.groupby(keys).size().eq(6).all() and not d.duplicated(keys + ["rule"]).any()
    )
    chosen = d[d.day.notna()]
    assert (chosen.day >= chosen.floor).all() and (chosen.floor >= chosen.onset).all()
    assert chosen[chosen.rule == "confirm"].age.ge(3).all()
    assert chosen[chosen.rule == "confirm"].advance.ge(0.05 - 1e-10).all()
    assert (d.entry.isna() | (d.entry > d.day)).all()
    if not extra:
        for _, s in d[d.spaced].groupby(["symbol", "rule"]):
            assert s.moment.sort_values().diff().dropna().ge(63).all()
    for a in ("20", "63", "126"):
        x = d[d["status" + a] == "complete"]
        y = d[d["status" + a] != "complete"]
        assert y["return" + a].isna().all()
        assert x["held" + a].isin([0, 1]).all()
        assert x["mae" + a].le(1.0e-11).all()
        assert ((x["return" + a].gt(0) & x["held" + a].eq(1)) == x["joint" + a]).all()
        close((1 + x["return" + a]) * 10025 / 9975, (1 + x["net50" + a]) * 10050 / 9950)
    file = "extra_pairs.csv" if extra else "reversal_pairs.csv"
    p = csv(file)
    for pool in (
        ("additional",)
        if extra
        else ("us", "overseas", "member", "SPY", "GSPC", "EWH", "HSI")
    ):
        s = d if extra else d[(d.pool == pool) | (d.symbol == pool)]
        ref = s[s.rule == "dip"].set_index(keys)
        for name in ["rsi", "bounce", "breakout", "confirm", "ma50"]:
            t = s[(s.rule == name) & (s.status63 == "complete")].set_index(keys)
            b = ref.loc[t.index]
            row = p[(p.group == pool) & (p.rule == name) & (p.horizon == 63)].iloc[0]
            assert len(t) == row["count"]
            for metric in ("joint", "held", "common", "return", "mae"):
                close(row[metric], t[metric + "63"].mean())
                close(row["base_" + metric], b[metric + "63"].mean())


def verify():
    manifest = OUT.parent / "SHA256SUMS"
    if manifest.is_file():
        for row in manifest.read_text().splitlines():
            digest, name = row.split("  ")
            data = OUT.parent / name
            assert hashlib.sha256(data.read_bytes()).hexdigest() == digest, Path(
                name
            ).name
    paths()
    events()
    events(True)
    update(check=True)
    print(
        "PASS | 88 paths | 279440 daily marks | 368 sensitivity cases | reversal events | UI totals"
    )


if __name__ == "__main__":
    verify()
