import sys
from pathlib import Path
import pytest
import pandas as pd
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.regime_model import (
    trend,
    weights,
    regime_signal,
    defensive_ok,
    etf_forward,
    report,
)
from scripts.backtest_regimes import run, lock


def prices():
    dates = pd.bdate_range("2002-01-01", "2003-01-31")
    return pd.DataFrame(
        {
            **{
                a + "_" + k: np.full(len(dates), 100.0)
                for a in ("SPY", "QQQ", "IEF")
                for k in ("open", "close")
            },
            "IRX": 0.0,
        },
        index=dates,
    )


def test_band_direction_and_bond_filter():
    assert trend(100, 100, True, 0.01) and not trend(100, 100, False, 0.01)
    assert weights("E", True, False) == (0.25, 0.75, 0.0, 0.0)
    assert weights("E", False, True) == (0.25, 0.0, 0.75, 0.0)
    assert weights("E", False, False) == (0.25, 0.0, 0.0, 0.75)
    spy = {d.date().isoformat(): 100.0 for d in prices().index}
    day = sorted(spy)[-2]
    spy[sorted(spy)[-3]] = 104
    spy[sorted(spy)[-1]] = 50
    assert regime_signal(spy, {}, day, "E")["side"] == "BULL"
    spy[day] = 90
    assert regime_signal(spy, {}, day, "E")["target"] is None
    assert regime_signal(spy, spy, day, "E")["target"] == (0.25, 0.0, 0.0, 0.75)
    assert regime_signal(spy, spy, "2002-01-02", "E") is None


def test_shift_one_open_and_no_holdout_input():
    data = prices()
    data.loc["2003-01-02", "SPY_close"] = 110
    a = run(data, "E", 2003, 10)
    assert a.loc["2003-01-02", "side"] == "BEAR"
    assert a.loc["2003-01-03", "side"] == "BULL"
    assert a.iloc[0]["return"] == pytest.approx(1 / (1 + 0.25 * 0.001) - 1)
    b = run(data, "E", 2003, 25)
    assert b.iloc[-1].nav < a.iloc[-1].nav
    data.loc["2003-01-20":, "QQQ_close"] = 70
    pd.testing.assert_frame_equal(a.iloc[:10], run(data, "E", 2003, 10).iloc[:10])
    with pytest.raises(ValueError):
        lock(pd.DataFrame(index=[pd.Timestamp("2019-01-02")]), "bad")


def test_defensive_requires_all_sixty_common_returns():
    spy = {f"{i:03}": 0.01 if i % 2 else -0.01 for i in range(60)}
    quiet = dict.fromkeys(spy, 0.0001)
    assert defensive_ok(quiet, spy, "059")
    assert not defensive_ok(dict.fromkeys(spy, -0.01), spy, "059")
    assert not defensive_ok({k: 5 * v + 0.01 for k, v in spy.items()}, spy, "059")
    quiet.pop("000")
    assert not defensive_ok(quiet, spy, "059")


def test_frozen_etf_next_open_and_data_hold():
    p = dict(
        date="2026-12-10",
        captured_at="2026-12-10T22:00:00Z",
        version=4,
        archive="a",
        regime_verified=True,
        market_signal=dict(day="2026-12-10", target=[0.25, 0.75, 0, 0]),
    )
    d = dict(
        date="2026-12-11",
        archive="b",
        version=4,
        etf_factors=dict(previous=p["date"], overnight=[2, 1, 1], intraday=[1, 1.1, 1]),
    )
    assert etf_forward([dict(p, version=3), d])["sessions"] == 0
    assert etf_forward([p, d], 0)["net_pct"] == pytest.approx(7.5)
    assert etf_forward([p, d])["net_pct"] < 7.5
    assert (
        etf_forward([dict(p, captured_at="2026-12-11T14:31:00Z"), d])["status"]
        == "DATA_HOLD"
    )
    assert etf_forward([p, dict(d, etf_factors=None)])["status"] == "DATA_HOLD"


def test_live_choice_matches_preregistered_lock():
    import json

    doc = Path(__file__).resolve().parents[2] / "docs" / "regime-training-lock.json"
    train = json.loads(doc.read_text())
    assert report()["selected"] == train["selected"]
    assert report()["passed"] == all(
        report()["holdout"][train["selected"]][cost]["cagr"] >= 20
        for cost in ("10", "25")
    )
