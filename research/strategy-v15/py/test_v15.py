"""Regression checks with *all* strategy/market/time/cost combinations."""

import pandas as pd
import pytest
from review15 import HOME, source_check, validate


def test_all_combinations():
    paths = validate()
    assert len(paths) == 116 and paths.error.max() < 1.0e-8
    assert len(paths[paths.bps.eq(25)]) == 24

    def result(scope, period):
        return paths[
            (paths.scope == scope) & (paths.period == period) & (paths.bps == 25)
        ].iloc[0]

    core = result("large", "linked")
    assert (
        core.cagr == pytest.approx(0.258136468937)
        and core.hits == 163
        and core.windows == 325
    )
    assert core.drawdown < 0.4 and result("large", "later").cagr > 0.2
    assert result("sp500", "late").cagr < 0.2 and result("nasdaq", "linked").cagr < 0.2
    assert result("filings", "overlap").cagr < 0.2
    recent = result("filings", "recent")
    assert recent.cagr == pytest.approx(0.368491738546) and recent.drawdown > 0.4
    assert recent.windows == 0


def test_no_fund_or_filing_lookahead_and_no_hidden_scope_change():
    _, cov, overlap = source_check()
    assert cov.scope.min() >= 3500 and cov.largest.sum() == 30000
    assert overlap.shared_scope.mean() == pytest.approx(448.1111111)
    assert overlap.top10_shared.mean() == pytest.approx(8 + 1 / 3)
    assert overlap.loc[overlap.bull, "target_overlap"].mean() == pytest.approx(0.812)
    filings = HOME / "out/filings"
    assert pd.read_csv(filings / "gaps.csv").empty
    for name in ["linked", "overlap", "recent"]:
        orders = pd.read_csv(filings / (name + "_orders.csv"))
        assert orders.signal.isin(cov.signal).all()
        assert (
            orders.trade.tolist()
            == cov.set_index("signal").loc[orders.signal, "trade"].tolist()
        )
        assert orders.missing.sum() == 0


def test_target_invariant_through_boundary_repair():
    out = HOME / "out"
    check = pd.read_csv(out / "boundary_recheck.csv")
    assert len(check) == 6 and check.monthly_signal_sha256.nunique() == 1
    fixes = check[check.stage.eq("after")]
    for row in fixes.itertuples():
        stats = (
            pd.read_csv(out / "filings" / (row.period + "_grid.csv"))
            .query("bps==25")
            .iloc[0]
        )
        assert stats.cagr == pytest.approx(row.cagr)
        assert stats.drawdown == pytest.approx(row.drawdown)
        assert row.blocked == 0
    restored = pd.read_csv(out / "filings/boundary.csv")
    assert len(restored) == 81 and restored.anchored.sum() == 70
    orders = pd.read_csv(out / "filings/recent_orders.csv")
    assert orders.trade.iloc[0] == "2025-01-02" and "JEF" in orders.held.iloc[0].split()
