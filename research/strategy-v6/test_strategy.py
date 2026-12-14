"""Offline regression tests use synthetic instruments. No market files required."""

from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest
from config import MODELS, neighbours
from execution import annual, rebalance, run, stats
from fit import select
from rules import choose, market, ranks, weights


def toy():
    cal = [
        "2019-12-31",
        "2020-01-02",
        "2020-01-31",
        "2020-02-03",
        "2020-02-28",
        "2020-03-02",
        "2020-03-31",
    ]
    names = ["SPY", "QQQ", "IEF", "GLD", "A", "B", "C"]
    return SimpleNamespace(
        dates=np.array(cal),
        year=np.array([int(x[:4]) for x in cal]),
        months=np.array([x[:7] for x in cal]),
        o=np.full((7, 7), 100.0),
        c=np.full((7, 7), 100.0),
        index={t: i for i, t in enumerate(names)},
        interest=np.zeros(7),
        rankings={(i, "D", 1): [t] for i, t in ((0, "A"), (2, "B"), (4, "C"))},
        signals={i: {"J": True} for i in [0, 2, 4]},
    )


def replay(p, bps=0, **kwargs):
    return run(
        p,
        "D101J",
        2020,
        2020,
        bps,
        settlements=kwargs.pop("settlements", {}),
        debug=True,
        **kwargs,
    )


def test_registry():
    assert len(MODELS) == 40
    for tick in MODELS:
        assert len(neighbours(tick)) == 3 and all(
            k[0] == tick[0] for k in neighbours(tick)
        )
    vals = {n: dict(cagr=0.1, drawdown=0.4) for n in MODELS}
    chosen, _, scores = select(vals)
    assert max(scores.values()) == 0
    assert list(chosen.values()) == ["A106J", "B106J", "C106J", "D101J", "E101J"]


def test_incoming_gap_cost_and_drift():
    p = toy()
    p.c[0, 4] = 20
    p.o[1, 4] = 125
    p.o[3, 4] = 80
    p.o[3, 5] = 200
    p.c[3:, 5] = 210
    p.o[4:, 5] = 210
    a = replay(p, 25)
    f = 0.0025
    assert a.frame.close.iloc[0] == pytest.approx(0.8 / (1 + f))
    assert a.frame.pre.iloc[2] == pytest.approx(0.64 / (1 + f))
    assert a.frame.close.iloc[2] == pytest.approx(
        0.64 / (1 + f) * (1 - f) / (1 + f) * 1.05
    )
    assert a.trades[0]["signal"] == "2019-12-31"
    assert np.isclose(a.frame.close.iloc[-1], np.prod(1 + a.frame.ret))
    assert stats(a.frame)["drawdown"] >= 0.36
    assert annual(a.frame)[2020] == pytest.approx(a.frame.close.iloc[-1] - 1)


def test_true_turnover():
    x, c, tr, fee = rebalance(
        {"A": 0.55, "B": 0.45}, 0, {"A": 0.5, "B": 0.5}, 0.0025, set()
    )
    assert tr == pytest.approx(0.1)
    assert fee == pytest.approx(0.00025)
    assert c == pytest.approx(0)
    assert sum(x.values()) + fee == pytest.approx(1.0)


def test_blocked_new_and_existing():
    p = toy()
    p.o[3, 4:6] = np.nan
    a = replay(p)
    assert any(r[2] == "locked" for r in a.events)
    assert any(r[2] == "no_open" for r in a.events)
    assert a.trades[1]["post"] == {"A": 1.0}
    assert a.frame.cash.iloc[3] == 1.0
    assert any(r[2] == "deferred_exit" for r in a.events)


def test_settlement_conservative():
    p = toy()
    p.o[2:, 4] = np.nan
    a = replay(
        p, 25, settlements={"A": dict(last="2020-01-02", date="2020-01-31", gross=1.15)}
    )
    assert a.frame.cash.iloc[1] == 1 and a.frame.close.iloc[1] == pytest.approx(
        1.15 * (1 - 0.0025) / (1 + 0.0025)
    )
    assert a.events[0][2] == "settle"


def test_delay_and_causality():
    p = toy()
    z = replay(p, 10, delay=1)
    assert np.isclose(z.frame.iloc[0].cash, 1) and z.trades[0]["open"] == "2020-01-31"
    p = toy()
    before = replay(p, 10)
    p.c[4:] *= 3
    p.o[4:] *= 2
    after = replay(p, 10)
    assert list(before.frame.close[:3]) == list(after.frame.close[:3])
    assert before.trades[1] == after.trades[1]


def test_cold_and_buffer():
    s = np.linspace(100.0, 140.0, 230)
    s[-1] = np.mean(s[-201:-1])
    m = market(
        s,
        np.linspace(20.0, 21.0, 10),
        np.linspace(110.0, 100.0, 127),
        np.linspace(100.0, 110.0, 127),
    )
    assert m["J"] and m["T"] and m["T_safe"] == "GLD" and m["J_safe"] is None
    s[-1] = 90.0
    assert not market(s, np.ones(10), np.ones(127), np.ones(127))["J"]
    with pytest.raises(ValueError):
        market(np.ones(200), np.ones(10), np.ones(127), np.ones(127))
    assert choose(list("ABCDE"), ["D", "E"], 2) == ["D", "A"]
    assert weights("J", {"J": False, "J_safe": "IEF"}, [], [], 3) == {
        "SPY": 0.25,
        "IEF": 0.75,
    }
    assert weights("J", {"J": True}, ["A", "B"], [], 3) == {"A": 1 / 3, "B": 1 / 3}


def test_zero_if_insufficient_names_and_alpha_order():
    names = ["A", "C", "B"]
    a = pd.DataFrame(dict(ticker=names, asset=names, kind="stock", adv=3e7))
    for col in "r63 r126 r252 l126 l252 near vol r504 r756 breadth accel".split():
        a[col] = 0.1
    assert ranks(a, "C", 2) == []
    assert ranks(a, "A", 1) == ["A", "B", "C"]
    a.loc[a.ticker == "C", "r252"] = 0.3
    assert ranks(a, "A", 1) == ["C", "A", "B"]
