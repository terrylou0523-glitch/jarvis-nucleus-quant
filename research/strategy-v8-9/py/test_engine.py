from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest
from adaptive import FACTORS, calibration, correlation, update_ic
from control import neighbors, universe
from ledger import choose, rebalance, run
from market import breadth_switch, switches
from scipy.stats import spearmanr
from scores import metrics, yearly
from screen import price_rows
from verify import audit


def tiny(n=25, version=8):
    dates = np.arange(
        np.datetime64("2000-01-03"),
        np.datetime64("2000-01-03") + np.timedelta64(n, "D"),
    )
    d = dates.astype(str).tolist()
    state = np.ones(n, dtype=bool)
    row = {
        "signal": "1999-12-31",
        "trade": d[0],
        "J": True,
        "W": True,
        "ranks": {
            "M500": [0, 1, 2, 3, 4, 5, 6],
            "E500": [0, 1, 2, 3, 4, 5, 6],
            "safe": list(range(12)),
        },
    }
    return SimpleNamespace(
        version=version,
        ids=np.arange(1, 13),
        dates=dates,
        days=d,
        years=np.full(n, 2000),
        ypos={2000: np.arange(n)},
        bills=np.zeros(n),
        returns=np.zeros((n, 12)),
        tradeable=np.ones((n, 12), bool),
        signals={0: row},
        guards={"D": state, "N": np.ones(n, dtype=bool)},
    )


def test_number_and_neighborhood():
    for version in (8, 9):
        _, models, all_sets = universe(version)
        assert len(models) == 40 and len(all_sets) == 60
        for c in models:
            assert len(neighbors(c, models)) == 3 and c not in neighbors(c, models)


def test_keep_existing_holdings_and_real_bear_allocation():
    p = tiny()
    row = p.signals[0]
    weights, _ = choose("ML06J", row, {6: 0.2}, True)
    assert set(weights) == {0, 1, 2, 3, 4, 6}
    row["J"] = False
    weights, state = choose("ML06J", row, {}, True)
    assert not state and sum(weights.values()) == pytest.approx(0.25)
    assert len(weights) == 12


def test_no_signal_day_return_or_next_close_windfall():
    p = tiny()
    p.returns[0, :] = 1.0
    a = run(p, "ML06J", 2000, 2000, 25, detail=True)
    assert a.nav[0] == pytest.approx(1 / 1.0025)
    assert a.nav[-1] == pytest.approx(a.nav[0])
    p.returns[1, :] = 0.5
    b = run(p, "ML06J", 2000, 2000, 25)
    c = run(p, "ML06J", 2000, 2000, 25, delay=1)
    assert b.nav[-1] == pytest.approx(a.nav[0] * 1.5)
    assert c.nav[-1] == pytest.approx(a.nav[0])


def test_debits_on_both_sides():
    got, cash, cost, turn = rebalance({1: 1.0}, 0.0, {2: 1.0}, set(), 25)
    assert got[2] == pytest.approx((1 - 0.0025) / (1 + 0.0025))
    assert (
        cost == pytest.approx(turn * 0.0025)
        and turn == pytest.approx(1 + got[2])
        and cash < 1e-10
    )


def test_no_quote_does_not_buy_or_sell():
    p = tiny()
    p.tradeable[0, 0] = False
    p.returns[1, 0] = 5
    a = run(p, "ML06J", 2000, 2000, 0, detail=True)
    assert a.nav[-1] == pytest.approx(1) and a.cash[0] == pytest.approx(1 / 6)
    assert a.exceptions[0][2] == "unfilled"
    p = tiny()
    p.tradeable[2:5, 0] = False
    p.signals[3] = {
        **p.signals[0],
        "signal": p.days[2],
        "trade": p.days[3],
        "ranks": {"M500": [1, 2, 3, 4, 5, 6]},
    }
    p.returns[5, 0] = 0.06
    a = run(p, "ML06J", 2000, 2000, 0, detail=True)
    assert a.nav[4] == pytest.approx(1) and a.nav[5] == pytest.approx(1.01)
    assert "delayed_sale" in [x[2] for x in a.exceptions]


@pytest.mark.parametrize("haircut", [0.0, 0.3, 1.0])
def test_terminal_loss_scenarios(haircut):
    p = tiny()
    p.tradeable[2:, 0] = False
    p.returns[2:, 0] = np.nan
    a = run(p, "ML06J", 2000, 2000, 0, haircut=haircut, detail=True)
    assert a.nav[20] == pytest.approx(1) and a.nav[21] == pytest.approx(
        1.0 - haircut / 6
    )
    assert sum(x[2] == "terminal_loss" for x in a.exceptions) == 1


def test_daily_risk_cuts_later_shares_and_replays():
    p = tiny(version=9)
    p.guards["D"][3:10] = False
    p.returns[3, :] = -0.1
    p.returns[4, :] = -0.1
    v = run(p, "EL06D", 2000, 2000, 25, detail=True)
    assert v.before[3] / v.nav[2] == pytest.approx(0.9)
    assert v.before[4] / v.nav[3] == pytest.approx(0.975)
    assert v.cash[3] == pytest.approx(0.75) and v.cash[10] < 1.0e-10
    assert audit(p, "EL06D", 2000, 2000, 25, v)["instructions"] == 3


def test_stable_market_bands_and_emergency_release():
    assert breadth_switch(False, 0.55)
    assert not breadth_switch(True, 0.45)
    assert breadth_switch(True, 0.5) and not breadth_switch(False, 0.5)
    values = np.r_[np.full(205, 100.0), 112.0, 104.0, 110.0]
    slow, fast = switches(values)
    assert slow[-2] and not fast[-2] and fast[-1]
    a, b = switches(values[:-1])
    assert np.array_equal(slow[:-1], a) and np.array_equal(fast[:-1], b)


def test_rank_cross_section_before_price_filters():
    ids = np.arange(1, 6)
    p = np.full((20, 5), 10.0)
    p[-1, 0] = -10
    p[-1, 2] = 3
    r = np.zeros((252, 5))
    r[-1, 3] = np.nan
    base, n = price_rows(ids, r, p, np.array([6, 5, 9, 3, 2]), cap_limit=4)
    assert n == 5 and list(base.index) == [2] and base.cap_rank.iloc[0] == 2


def test_feature_strength_and_winner_suppression():
    ids = np.array([1, 2])
    r = np.zeros((252, 2))
    r[-6:, 0] = 0.01
    r[-1, 1] = 0.3
    x, _ = price_rows(ids, r, np.full((20, 2), 10.0), np.ones(2))
    assert x.loc[1, "smooth"] == pytest.approx(0.01) and x.loc[
        2, "smooth"
    ] == pytest.approx(0.0)
    assert (x.near == 1.0).all()


def test_complete_historical_label_only():
    w = np.zeros(len(FACTORS))
    w[0] = 0.05
    old = [(pd.Period("1980-01", "M"), "1980-03-03", w) for _ in range(24)]
    assert calibration(old, "1980-03-31")[0] > 1 / len(w)
    with pytest.raises(AssertionError):
        calibration(old, "1980-03-03")
    with pytest.raises(AssertionError):
        calibration([(pd.Period("1980-02", "M"), "1980-02-29", w)], "1980-03-31")


def test_ic_ties_and_missing_pairs():
    x = np.arange(155, dtype=float)
    f = pd.DataFrame({"x": x % 11, "y": x % 20, "z": np.ones(len(x))})
    f.loc[::6, "y"] = np.nan
    rho = correlation(f, x)
    assert rho[0] == pytest.approx(spearmanr(f.x, x).statistic)
    good = f.y.notna()
    assert rho[1] == pytest.approx(spearmanr(f.y[good], x[good]).statistic)
    assert np.isnan(rho[2])


def test_bought_close_is_excluded_in_training_label():
    ids = np.arange(1, 151)
    r = np.zeros((4, len(ids)))
    r[0] = ids
    r[1] = -ids / 200
    r[2] = ids / 200
    p = np.ones_like(r)
    x = pd.DataFrame({"x": ids}, index=ids)
    assert update_ic((1, x), ids, r, p, 2)[0] == pytest.approx(1.0)


def test_stress_no_lookahead_future_prices():
    p = tiny(version=9)
    a = run(p, "EL06D", 2000, 2000, 10)
    p.returns[12:] = 0.5
    p.guards["D"][15:] = False
    b = run(p, "EL06D", 2000, 2000, 10)
    assert np.array_equal(a.nav[:12], b.nav[:12])
    assert a.schedule[0] == b.schedule[0]


def test_yearly_and_annualization_use_elapsed_trading_dates():
    ds = np.array(["2019-12-31", "2020-01-02", "2020-12-31"], dtype="datetime64[D]")
    p = SimpleNamespace(
        dates=ds,
        years=np.array([2019, 2020, 2020]),
        ypos={2019: [0], 2020: [1, 2]},
        ends=np.array([0, 1, 2]),
    )
    # Use a full twelve-month calendar for window metrics.
    r = np.array([-0.01, 0.1, -0.05])
    yearly_ret = yearly(p, 2019, 2020, r)
    assert yearly_ret[2019] == pytest.approx(-0.01) and yearly_ret[
        2020
    ] == pytest.approx(0.045)
    p.dates = pd.date_range("2021-01-01", "2023-12-31", freq="B").to_numpy(
        dtype="datetime64[D]"
    )
    p.years = p.dates.astype("datetime64[Y]").astype(int) + 1970
    p.ypos = {y: np.where(p.years == y)[0] for y in [2021, 2022, 2023]}
    p.ends = np.r_[
        np.flatnonzero(np.diff(p.dates.astype("datetime64[M]").astype(int))),
        len(p.dates) - 1,
    ]
    daily = np.full(len(p.dates), 0.001)
    score = metrics(p, 2021, 2023, daily)
    assert score["windows"] == score["hits"] == 1 and score["drawdown"] == 0
    assert score["median_window"] == pytest.approx(1.001 ** (len(daily) / 3) - 1.0)


def test_excess_after_removing_the_best_calendar_year():
    from inference import consistent

    d = consistent({1: 0.32, 2: 0.01, 3: 0.09}, {1: 0.1, 2: 0.08, 3: 0.08})
    assert d["majority"] and not d["omit_best"] and d["highest_year"] == 1


def test_bootstrap_uses_common_dates():
    from inference import bootstrap

    a = np.random.default_rng(0).normal(0.0002, 0.01, 350)
    z = bootstrap(pd.DataFrame({"US": a, "same": a}), 350 / 252, reps=1000)
    assert z.iloc[0]["excess_p"] == 1 and z.iloc[0]["excess_high"] == pytest.approx(0)
