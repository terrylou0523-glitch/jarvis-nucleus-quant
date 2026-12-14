"""Offline public-output integrity checks."""

import pandas as pd
from review14 import HOME, validate


def test_replayed_calendar_and_paths():
    rows = validate()
    assert len(rows) == 126 and rows.error.max() < 1.0e-9
    p = rows[(rows.scope == "large") & (rows.code == "P10") & (rows.bps == 25)]
    assert (p.cagr >= 0.2).all() and p[p.period == "linked"].hits.item() == 163


def test_independent_action_agreement():
    cross = pd.read_csv(HOME / "out/crosscheck.csv")
    assert len(cross) == 111 and cross.shift_days.abs().max() <= 4
    assert (cross.difference < 0.01).sum() == 107
    assert set(cross[cross.difference >= 0.01].key) == {"z082", "z110", "z113", "z121"}


def test_stress_bounds():
    for label in ("broad", "large", "mid"):
        base = HOME / "out" / label
        rows = pd.read_csv(base / "linked_grid.csv")
        bounds = pd.read_csv(base / "linked_recovery.csv")
        for item in rows[rows.bps.gt(0)].itertuples():
            pair = bounds[bounds.code.eq(item.code) & bounds.bps.eq(item.bps)]
            assert set(pair.recovery) == {0, 1}
            assert pair.cagr.min() - 1.0e-9 <= item.cagr <= pair.cagr.max() + 1.0e-9
