"""Synthetic price paths. No network connection or authenticated data."""

from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest
from bottom16 import assess, net, process
from ledger import rebalance
from reconcile16 import solve
from reserve16 import replay
from risk16 import CODES, execute, orders, position, reference_orders, stage
from risk_checks16 import factors


def fixture():
    days = pd.bdate_range("2024-01-01", periods=83)
    h = 1
    return SimpleNamespace(
        days=days.strftime("%Y-%m-%d").tolist(),
        labels=["AAA", "SPY"],
        spy=1,
        proof={},
        bills=np.zeros(len(days)),
        returns=np.zeros((len(days), 2)),
        tradeable=np.ones((len(days), 2), bool),
        groups={
            h: {"bull": True},
            24: {"bull": True},
            48: {"bull": True},
            69: {"bull": True},
        },
        weeks=days.to_period("W-FRI").asi8,
        orders={"demo": {h: {"names": [0], "bull": True}}},
        ypos={2024: np.arange(h, len(days))},
    )


def plan(p, code):
    shadow, info = execute(p, 2024, 2024, 25, reference_orders(p, "demo"), capture=True)
    return orders(p, code, "demo", shadow, info.snapshot)


def test_drawdown_hysteresis_and_hold_level():
    points = [0.10, 0.07, 0.18, 0.15, 0.051, 0.05, 0.04]
    state = 1.0
    y = []
    for z in points:
        state = stage(z, state)
        y.append(state)
    assert y == [0.5, 0.5, 0.25, 0.25, 0.25, 1.0, 1.0]
    assert position("L", 1.0, 0.92, 1.0) == 0.0
    assert position("T", 1.0, 1.02, 1.20) == 0.0
    assert position("S", 1.0, 0.88, 1.0) == 0.5
    assert position("S", 0.5, 0.87, 1.0) == 0.5
    assert position("X", 0.5, 0.79, 1.0) == 0.0


def test_signal_only_uses_prior_close_and_never_evades_gap():
    p = fixture()
    p.returns[3, 0] = -0.08
    p.returns[4, 0] = -0.20
    x = plan(p, "L")
    assert 3 not in x and x[4].cuts == ((0, 1.0),)
    assert x[24].reloads == (0,)
    a, m = execute(p, 2024, 2024, 0, x, capture=True)
    # 10% initial position, -8% trigger then -20% at exit.
    assert a.nav[4 - a.lo] == pytest.approx(0.9 + 0.1 * 0.92 * 0.8)
    assert m.snapshot[4 - a.lo + 1] == {}
    assert m.log[1]["signal"] == p.days[3] and m.log[1]["day"] == p.days[4]
    p.returns[5, 0] = 0.1
    b, _ = execute(p, 2024, 2024, 0, x, lag=1)
    assert b.nav[5 - b.lo] == pytest.approx(0.9 + 0.1 * 0.92 * 0.8 * 1.1)


@pytest.mark.parametrize("code", CODES)
def test_changing_future_returns_does_not_change_existing_orders(code):
    p = fixture()
    p.returns[2:, 0] = np.random.default_rng(20).uniform(-0.15, 0.17, len(p.days) - 2)
    a = plan(p, code)
    p.returns[42:, 0] = np.random.default_rng(100).normal(0, 0.05, len(p.days) - 42)
    b = plan(p, code)
    for h in range(1, 43):
        assert a.get(h) == b.get(h)


def test_stop_is_deferred_when_stock_does_not_trade():
    p = fixture()
    p.returns[2, 0] = -0.12
    p.tradeable[3:5, 0] = False
    p.returns[3:5, 0] = np.nan
    p.returns[5, 0] = -0.15
    o = plan(p, "L")
    a, extra = execute(p, 2024, 2024, 0, o, capture=True)
    assert a.flow[3 - a.lo] == 0 and a.flow[4 - a.lo] == 0
    assert a.flow[5 - a.lo] == pytest.approx(0.1 * 0.88 * 0.85)
    assert extra.snapshot[4] and not extra.snapshot[5]


def test_ladder_only_sells_remaining_quantity_and_does_not_repeat():
    p = fixture()
    p.returns[2, 0] = -0.12
    p.returns[3, 0] = -0.01
    p.returns[5, 0] = -0.11
    o = plan(p, "S")
    assert o[3].values == {0: 0.5} and 4 not in o and 5 not in o
    assert o[6].values == {0: 1.0}
    assert o[24].reloads == (0,)
    a, _ = execute(p, 2024, 2024, 0, o)
    assert a.flow[3 - a.lo] == pytest.approx(0.05 * 0.88 * 0.99)
    assert a.flow[6 - a.lo] == pytest.approx(0.05 * 0.88 * 0.99 * 0.89)


def test_stop_wins_if_it_is_triggered_on_month_end():
    p = fixture()
    p.returns[23, 0] = -0.25
    o = plan(p, "L")
    assert o[24].cuts == ((0, 1.0),) and not o[24].reloads
    assert o[48].reloads == (0,)


def test_fee_solver_has_no_lookthrough_or_leverage():
    rng = np.random.default_rng(682)
    for _ in range(100):
        old = dict(enumerate(rng.dirichlet(np.ones(8))[:7]))
        cash = 1 - sum(old.values())
        w = dict(enumerate(rng.dirichlet(np.ones(7)), start=2))
        after, balance, cost, turn = rebalance(old, cash, w, set(), 25)
        assert solve(1.0, old, w) == pytest.approx(cost, abs=1e-12)
        assert sum(after.values()) + balance + turn * 0.0025 == pytest.approx(1.0)
        assert balance >= 0.0


def test_circular_path_statistics_equal_full_path():
    rng = np.random.default_rng(31)
    g = rng.uniform(0.9, 1.1, (14, 3))
    before = g + rng.uniform(0, 0.003, (14, 3))
    end, peak, trough, dd = factors(g, before, 6)
    for start in range(len(g)):
        idx = (start + np.arange(6)) % len(g)
        nav = g[idx].cumprod(axis=0)
        pre = before[idx] * np.vstack([np.ones(3), nav[:-1]])
        path = np.log(
            np.vstack([np.ones(3), np.stack([pre, nav], axis=1).reshape(-1, 3)])
        )
        np.testing.assert_allclose(end[start], path[-1])
        np.testing.assert_allclose(peak[start], path.max(axis=0), atol=1e-12)
        np.testing.assert_allclose(trough[start], path.min(axis=0), atol=1e-12)
        np.testing.assert_allclose(
            dd[start],
            (np.maximum.accumulate(path, axis=0) - path).max(axis=0),
            atol=1e-12,
        )


def test_next_close_can_break_the_floor_and_returns_need_an_extra_close():
    v = [90.0, 88.0, 110.0, 114.0, 132.0]
    t = [str(i) for i in range(6)]
    z = assess(v, t, 0, 0, 3, 0, 0, "gap")
    assert z["held3"] == 0 and z["joint3"] == 0
    assert z["return3"] == pytest.approx(net(132 / 88, 25))
    y = assess(v[:-1], t, 0, 0, 3, 0, 0, "gap")
    assert y["held3"] == 0 and y["status3"] == "gap" and "return3" not in y
    later = assess(v[:-1], t[:4], 0, 0, 3, 0, 0, "gap")
    assert later["status3"] == "pending"
    # The exit day alone is not in the specified 3-close floor window.
    q = assess([90.0, 95.0, 92.0, 91.0, 87.0], t, 0, 0, 3, 0, 0, "gap")
    assert q["held3"] == 1 and q["joint3"] == 0


def test_membership_must_hold_at_onset_and_signal():
    v = (
        [100.0] * 270
        + [80.0, 76.0, 75.0, 75.5, 76.0, 76.4, 77.0, 78.0, 80.0, 82.0, 85.0, 87.0, 90.0]
        + [93.0] * 80
    )
    days = pd.bdate_range("2015-01-01", periods=len(v)).strftime("%Y-%m-%d").tolist()
    member = np.ones(len(v), dtype=bool)

    def records():
        return list(process("AAA", "member", days, v, {}, member=member))

    assert len(records()) == 6 and records()[4]["status63"] == "complete"
    member[278:] = False
    assert (
        records()[4]["status63"] == "no_signal"
        and records()[4]["reason"] == "left_index"
    )
    member[270] = False
    assert not records()


def test_25_percent_sleeve_never_stacks_and_realizes_both_costs():
    p = pd.Series(100.0, index=pd.bdate_range("2000", periods=140).strftime("%Y-%m-%d"))
    b = pd.Series(0.0, index=p.index)
    stats = replay(p, b, [p.index[i] for i in [0, 10, 62, 63, 89, 130]], "confirm", 25)
    factor = (1 - 0.0025) / (1 + 0.0025)
    assert stats["cycles"] == 3
    assert stats["final"] == pytest.approx(0.75 * factor + 0.25 * factor**2)
    assert stats["avg_exposure"] <= 1.0
    assert stats["cost_per_initial"] + stats["final"] == pytest.approx(1.0)
