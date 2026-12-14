"""Only published v4 closing signals can switch the stock sleeves to defense."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parents[1]))
from app.forward_research import replay


def sessions(mode="VALUE", tickers="ABCDEF"):
    result = []
    for day in range(7, 12):
        dt = f"2026-12-{day:02d}"
        names = [
            dict(
                ticker=t,
                sector=t,
                stop=95,
                dollar_volume=1e8,
                volatility=0.01,
                pivot=98,
                confirmed=True,
                defensive_ok=True,
            )
            for t in tickers
        ]
        result.append(
            dict(
                version=4,
                date=dt,
                captured_at=dt + "T22:00:00Z",
                regime_verified=True,
                market_side="BULL" if day == 7 else "BEAR",
                gross_limit=1.0 if day == 7 else 0.25,
                risk_multiplier=1.0 if day == 7 else 0.5,
                targets={mode: names},
                scored=list(tickers),
                trend10=dict(above=True),
                execution={r["ticker"]: dict(r) for r in names},
                bars={t: dict(open=100, low=99, close=100) for t in tickers},
                allow_entries=True,
                ready=True,
            )
        )
    return result


def test_entry_filter_version_and_prior_close():
    h = sessions(tickers="ABC")
    prior = h[1]
    a, b, c = prior["targets"]["VALUE"]
    # Use a 9% stop so the single-stock 1/6 cap cannot obscure risk scaling.
    a["stop"] = 91
    b["defensive_ok"] = False
    del c["defensive_ok"]
    h[2]["market_side"] = "BULL"
    p = replay(h[1:3], "VALUE")
    assert [t["ticker"] for t in p["trade_ledger"]] == ["A"]
    assert p["trade_ledger"][0]["signal_time"] == prior["captured_at"]
    assert p["version"] == "forward-v4"
    bull = dict(prior, market_side="BULL", risk_multiplier=1, gross_limit=1)
    q = replay([bull, h[2]], "VALUE")
    assert q["trade_ledger"][-1]["shares"] >= 2 * p["trade_ledger"][0]["shares"]
    for version in (2, 3):
        old = dict(prior, version=version)
        assert len(replay([old, h[2]], "VALUE")["trade_ledger"]) == 3
        old["allow_entries"] = False
        assert not replay([old, h[2]], "VALUE")["trade_ledger"]


@pytest.mark.parametrize("cost_bps", [10, 20])
def test_defense_trims_once_and_books_partial_pnl(cost_bps):
    h = sessions()
    h[1].update(allow_entries=False, ready=False)
    for obs in h[2:]:
        for bar in obs["bars"].values():
            bar.update(open=110, low=108, close=110)
    p = replay(h[:4], "VALUE", cost_bps)
    trims = [r for r in p["trade_ledger"] if r["reason"] == "BEAR_GROSS_LIMIT"]
    assert len(trims) == 6 and {r["trade_date"] for r in trims} == {h[2]["date"]}
    assert all(r["fill_price"] < 110 for r in trims)
    assert 0.235 < p["invested_value"] / p["equity_mtm"] <= 0.25
    assert p["realized_pnl_usd"] == pytest.approx(
        sum(t["pnl_usd"] for t in trims), abs=0.04
    )
    assert p["realized_pnl_usd"] + p["unrealized_pnl_usd"] == pytest.approx(
        p["equity_mtm"] - 100000, abs=0.02
    )
    h[3]["targets"]["VALUE"] = []
    closed = replay(h, "VALUE", cost_bps)
    assert closed["closed_count"] == 6
    assert closed["unrealized_pnl_usd"] == 0
    assert closed["realized_pnl_usd"] == pytest.approx(
        closed["equity_mtm"] - 100000, abs=0.02
    )


def test_defense_respects_gap_exit_held_prices_and_next_available_open():
    h = sessions()
    bars = h[2]["bars"]
    bars["A"].update(open=85, low=80, close=85)
    bars["B"]["hold"] = True
    bars["C"]["open"] = None
    p = replay(h[:3], "VALUE")
    sales = {
        t["ticker"]: t for t in p["trade_ledger"] if t["action"].startswith("SELL")
    }
    assert sales["A"]["reason"] == "OPEN_GAP" and sales["A"]["fill_price"] < 85
    assert not {"B", "C"}.intersection(sales)
    assert all(sales[t]["action"] == "SELL_EXIT" for t in "DEF")
    assert not any(
        t["action"].startswith("BUY") and t["trade_date"] == h[2]["date"]
        for t in p["trade_ledger"]
    )
    q = replay(h[:4], "VALUE")
    assert {
        t["ticker"] for t in q["trade_ledger"] if t["trade_date"] == h[3]["date"]
    } == {"B", "C"}
    assert q["invested_value"] <= 0.25 * q["equity_mtm"]


def test_unverified_signal_does_not_trigger_trims_or_new_buys():
    h = sessions()
    h[1]["regime_verified"] = False
    p = replay(h[:3], "VALUE")
    assert not any(t["trade_date"] == h[2]["date"] for t in p["trade_ledger"])
    assert not replay(h[1:3], "VALUE")["trade_ledger"]
    h[1].update(regime_verified=True, captured_at=h[2]["date"] + "T15:30:00Z")
    assert all(
        t["trade_date"] < h[2]["date"] for t in replay(h[:3], "VALUE")["trade_ledger"]
    )


def test_trend_reduction_and_bear_trim_use_one_opening_fill():
    h = sessions(mode="BLEND_HALF")
    h[1]["trend10"]["above"] = False
    h[2]["trend10"]["above"] = False
    p = replay(h[:4], "BLEND_HALF")
    sales = [t for t in p["trade_ledger"] if t["action"].startswith("SELL")]
    assert len(sales) == len({t["ticker"] for t in sales}) == 6
    assert all(t["trade_date"] == h[2]["date"] for t in sales)
    assert p["invested_value"] <= 0.25 * p["equity_mtm"]


def test_bear_screen_rechecked_for_vcp_follow_through():
    h = sessions(mode="VCP_STAGED", tickers="A")
    h[1]["bars"]["A"]["close"] = 105
    h[2]["bars"]["A"].update(open=105, low=104, close=105)
    assert replay(h[:3], "VCP_STAGED")["additions"] == 1
    h[1]["execution"]["A"]["defensive_ok"] = False
    assert replay(h[:3], "VCP_STAGED")["additions"] == 0


def test_new_defensive_basket_respects_total_cap_even_with_high_costs():
    h = sessions()
    h[1].update(gross_limit=1, risk_multiplier=1)
    for row in h[1]["targets"]["VALUE"]:
        row["stress_spread"] = 1000
        row["stop"] = None
    p = replay(h[1:3], "VALUE", 20)
    # An extreme fill premium immediately trips the 8% stop. Measure
    # the *opening* gross before the simulated intraday exits.
    buys = [t for t in p["trade_ledger"] if t["action"] == "BUY"]
    gross = sum(t["shares"] * 100 for t in buys)
    fees = sum(t["notional_usd"] for t in buys) - gross
    assert 0 < gross <= 0.25 * (100000 - fees)
    assert p["closed_count"] == len(buys)
    assert p["invested_value"] == 0
    for row in h[1]["targets"]["VALUE"]:
        row["stress_spread"] = 350
    normal = replay(h[1:3], "VALUE", 20)
    assert (
        0.23 * normal["equity_mtm"]
        < normal["invested_value"]
        <= 0.25 * normal["equity_mtm"]
    )
