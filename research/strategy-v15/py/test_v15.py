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


def test_trade_engine_equivalence_and_gap_stress_are_distinct():
    dest = HOME / "out/filings"
    observed = pd.read_csv(dest / "paper_screen.csv")
    assert len(observed) == 60 and observed.matched.all()
    assert observed.inputs_valid.sum() == 36
    assert (observed.assessed == 500).equals(observed.inputs_valid)
    stressed = pd.read_csv(dest / "coverage_stress.csv")
    assert len(stressed) == 9 and stressed.missing.eq(0).all()
    for key in ("linked", "overlap", "recent"):
        path = pd.read_csv(dest / (key + "_equity.csv.gz"))
        day = pd.read_csv(dest / (key + "_paper.csv"))
        assert len(day) == len(path) and day.day.tolist() == path.date.tolist()
        assert day[["error", "spy_error", "accounting_error"]].max().max() < 1.0e-8
        assert (day.nav / path.P10_25 - 1).abs().max() < 1.0e-8
        assert day.event.eq("FILLED").sum() == len(
            pd.read_csv(dest / (key + "_orders.csv"))
        )
        example = pd.read_csv(dest / (key + "_coverage_stress.csv.gz"))
        mark = stressed[(stressed.period == key) & (stressed.bps == 25)].iloc[0]
        assert example.date.equals(path.date) and example.all_months.equals(path.P10_25)
        assert example.strict.iloc[-1] ** (1 / mark.years) - 1 == pytest.approx(
            mark.cagr
        )
        assert 1 - (
            example.strict / example.strict.cummax().clip(lower=1)
        ).min() == pytest.approx(mark.drawdown, abs=1.0e-6)
    record = pd.read_csv(dest / "coverage_settlement.csv").iloc[0]
    assert (
        record.asset == "HZNP"
        and record.last_session < record.evidence_by < record.release
    )
    assert record.cash_usd == 116.5 and len(record.sha256) == 64


def test_dollar_attribution_includes_bills_and_all_costs():
    dest = HOME / "out/filings"
    x = pd.read_csv(dest / "recent_equity.csv.gz", index_col="date")
    delta = pd.read_csv(dest / "recent_attribution.csv")
    moves = delta.groupby("day").contribution.sum()
    expected = x.P10_25 - x.P10_25.shift(1, fill_value=1)
    assert (moves - expected).abs().max() < 1.0e-8
    risk = pd.read_csv(dest / "recent_decline_days.csv")
    assert (
        len(risk) == 27 and risk.down.ge(8).sum() == 12 and risk.distance.min() > 0.04
    )
    draw = pd.read_csv(dest / "recent_decline.csv", index_col="asset")
    part = delta[delta.day.gt(risk.date.iloc[0]) & delta.day.le(risk.date.iloc[-1])]
    contribution = (
        part.groupby("asset").contribution.sum() / x.loc[risk.date.iloc[0], "P10_25"]
    )
    assert (draw.contribution - contribution).abs().max() < 1.0e-8
    assert draw.contribution.sum() == pytest.approx(risk.P10_25.iloc[-1])
    assert draw.loc["FEES", "contribution"] < 0
