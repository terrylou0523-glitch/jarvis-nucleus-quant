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


def test_regime_comparison():
    from compare15 import RESULTS, compare

    actual = pd.DataFrame(compare())
    assert len(actual) == 72
    pd.testing.assert_frame_equal(actual, pd.read_csv(RESULTS), rtol=1e-10, atol=1e-11)
    for (key, period), group in actual.groupby(["scope", "period"]):
        base = pd.read_csv(HOME / "out" / key / (period + "_grid.csv"))
        p10 = base.query('code=="P10"').set_index("bps")
        assert group.trades.nunique() == 1
        assert group.sort_values("bps").regime_cagr.is_monotonic_decreasing
        for x in group.itertuples():
            orig = p10.loc[x.bps]
            assert x.p10_cagr == pytest.approx(orig.cagr, abs=1e-10)
            assert x.p10_dd == pytest.approx(orig.drawdown, abs=1e-10)
            assert x.p10_vol == pytest.approx(orig.vol, abs=1e-10)
            assert x.selection_gap + x.timing_gap == pytest.approx(
                x.p10_cagr - x.spy_cagr
            )
    for col in ["regime_cagr", "regime_dd", "regime_vol", "spy_cagr"]:
        groups = actual.groupby(["start", "end", "bps"])[col]
        assert (groups.max() - groups.min()).abs().max() < 1e-8


def test_regime_control_fees_and_close():
    import numpy as np
    from compare15 import simulate

    # Price doubles on the switch day. The old position earns the entire move.
    prices = [1.0, 2.0, 1.8, 1.9, 1.9]
    interest = [1.01, 1.02, 1.03, 1.04, 1.05]
    trades = {0: 1.0, 1: 0.25, 3: 1.0}
    for fee in [0, 10, 25, 50]:
        value, _ = simulate(prices, interest, trades, fee)
        cash = 1.0
        asset = 0.0
        path = []
        for i, level in enumerate(prices):
            if i:
                cash *= interest[i]
                asset *= level / prices[i - 1]
            if i in trades:
                w = trades[i]
                charge = 0.0
                for _ in range(12):
                    charge = abs((cash + asset - charge) * w - asset) * fee / 10000.0
                nav = cash + asset - charge
                asset = nav * w
                cash = nav - asset
            path.append(cash + asset)
        np.testing.assert_allclose(value, path, atol=1e-12, rtol=0)
    assert path[0] < 1 and path[-1] == path[-2]
    value, _ = simulate(prices, interest, trades, 0)
    assert value[1] == 2.0 and value[2] == pytest.approx(
        2.0 * (0.25 * 0.9 + 0.75 * 1.03)
    )


def test_exposure_report_keeps_short_periods_and_both_controls():
    x = pd.read_csv(HOME / "out/exposure.csv")
    assert len(x) == 576 and x.status.eq("estimated").sum() == 432
    assert not x.duplicated(["scope", "period", "bps", "spec", "book"]).any()
    assert x.spec.isin(["market", "six"]).all()
    assert x.book.isin(["p10", "regime", "spy", "relative"]).all()
    assert ((x.months < 60) == x.alpha_annual.isna()).all()
    assert x[x.scope.eq("filings")].status.eq("short").all()
    assert x.through.max() == "2026-10"
    good = x[x.months >= 60]
    assert good.alpha_diff.max() < 1.0e-11 and good.variance_diff.max() < 1.0e-14
    assert (good.low < good.alpha_annual).all() and (
        good.high > good.alpha_annual
    ).all()
    for k in [202, 576]:
        assert (good["p" + str(k)] - (k * good.p).clip(upper=1)).abs().max() < 1.0e-11
    stats = good.pivot(
        index=["scope", "period", "bps", "spec"], columns="book", values="alpha_annual"
    )
    assert (stats.p10 - stats.regime - stats.relative).abs().max() < 1e-10
    original = good[
        good.scope.eq("large")
        & good.period.eq("linked")
        & good.bps.eq(25)
        & good.spec.eq("six")
        & good.book.eq("p10")
    ].iloc[0]
    assert original.months == 359 and original.alpha_annual == pytest.approx(
        0.17032, abs=0.00001
    )


def test_early_scenarios_are_separate_and_fully_reproducible():
    from review_early15 import verify

    stats, error = verify()
    assert error < 1.0e-10 and len(stats) == 39
    assert len(stats[stats.code.eq("P10")]) == 27
    assert stats.loc[stats.series.eq("P10_25_70"), "claims"].tolist() == [53, 3, 50]
    assert (
        stats.loc[stats.period.eq("linked") & stats.code.eq("P10"), "cagr"].max() < 0.20
    )


def test_early_risk_panel_matches_all_three_costs_and_recoveries():
    import json
    import re

    table = pd.read_csv(HOME / "out/early/grid.csv").query(
        "period == 'linked' and code == 'P10'"
    )
    page = (HOME.parents[1] / "backend/app/static/index.html").read_text()
    data = page.split('id="p10-early"', 1)[1].split("}[studyView.fee]", 1)[0]
    for bps in (10, 25, 50):
        values = json.loads(re.search(rf"{bps}:(\[\[.*?\]\])", data).group(1))
        group = table[table.bps.eq(bps)].sort_values("recovery_pct")
        assert group.recovery_pct.tolist() == [0, 70, 100]
        assert values == group[["cagr", "drawdown"]].mul(100).round(2).values.tolist()


def test_investment_horizons_omit_incomplete_months_and_keep_every_scenario():
    from horizons15 import DETAIL, FILE, verify

    verify()
    s = pd.read_csv(FILE)
    w = pd.read_csv(DETAIL)
    assert len(s) == 594 and s.windows.eq(0).sum() == 180
    assert s.windows.sum() == len(w) == 52593
    assert w.end.max() == "2026-11-30"
    assert not w.duplicated(
        ["scope", "period", "bps", "recovery_pct", "years", "start"]
    ).any()
    dated = pd.to_datetime(w.end).dt.to_period("M").astype(int) - pd.to_datetime(
        w.start
    ).dt.to_period("M").astype(int)
    assert (dated + 1 == w.years * 12).all()
    assert (
        (s.loc[s.windows == 0, ["median", "hits", "minimum", "maximum"]].isna())
        .all()
        .all()
    )
    ten = w[
        (w.scope == "large") & (w.period == "linked") & (w.bps == 25) & (w.years == 10)
    ]
    assert len(ten) == 241 and ten.cagr.ge(0.20).sum() == 112
    blocks = ten[ten.nonoverlapping].sort_values("start")
    assert len(blocks) == 3 and blocks.cagr.ge(0.2).sum() == 2
    assert blocks.start.tolist()[1:] == ["2005-01-03", "2015-01-02"]
    # Independently recheck drawdowns of all rolling decades with a streaming peak.
    daily = pd.read_csv(
        HOME / "out/large/linked_equity.csv.gz", index_col="date"
    ).P10_25
    for window in ten.itertuples():
        first = daily.index.get_loc(window.start)
        peak = daily.iloc[first - 1] if first else 1.0
        biggest = 0.0
        for value in daily.loc[window.start : window.end]:
            peak = max(peak, value)
            biggest = max(biggest, 1 - value / peak)
        assert window.drawdown == pytest.approx(biggest, abs=1e-11)


def test_all_p10_horizon_panels_match_each_scope_and_fee():
    import json
    import runpy

    from review15 import FAMILIES

    defs = runpy.run_path(str(HOME.parent / "build_validation.py"))
    body = defs["HTML"].read_text().split('const AUDITED_PATHS = {', 1)[1]
    p10 = body.split('"P10": [', 1)[1].split("\n        ],", 1)[0]
    series = [json.loads(line.strip()[:-1]) for line in p10.splitlines() if line.strip()]
    cases = defs["CASES"]["P10"]
    assert len(series) == len(cases)
    data = pd.read_csv(HOME / "out/horizons.csv")
    seen = set()
    for (path, bmark, title), display in zip(cases, series):
        assert display["title"] == title and display["benchmark"] == bmark
        if not path.startswith("15/"):
            assert all("horizons" not in display[k] for k in ("10", "25", "50"))
            continue
        family, _, period = path[3:].partition(":")
        period = period or "linked"
        assert (family, period) not in seen
        seen.add((family, period))
        for fee in (10, 25, 50):
            ref = data[
                (data.scope == family) & (data.period == period) & (data.bps == fee)
            ].sort_values("years")
            actual = display[str(fee)]["horizons"]
            assert len(ref) == len(actual) == 6
            for r, q in zip(ref.itertuples(), actual):
                assert (q["years"], q["n"]) == (r.years, r.windows)
                if not r.windows:
                    assert len(q) == 2
                    continue
                assert q["hits"] == r.hits and q["both"] == r.both
                assert q["blocks"] == r.blocks and q["passed"] == r.block_hits
                assert abs(q["median"] - 100 * r.median) <= 0.005
                assert abs(q["minimum"] - 100 * r.minimum) <= 0.005
                assert (q["begin"], q["end"]) == (r.worst_start[:7], r.worst_end[:7])
    assert seen == {(f, p) for f in FAMILIES for p in FAMILIES[f]}
