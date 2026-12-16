"""Blank settlement closes can only use a matching one-session provider bar."""

from types import SimpleNamespace

import pandas as pd
import pytest

from app import public_sources
from app.daily_close import complete_close, complete_panel

DAY = "2026-12-15"


def samples():
    dates = pd.date_range("2026-12-14", periods=2, tz="America/New_York")
    raw = pd.DataFrame(
        {
            "Open": [90, 101],
            "High": [100, 105],
            "Low": [89, 99],
            "Close": [95, None],
            "Volume": [300, 400],
            "Adj Close": [94, None],
            "Dividends": [0, 0],
            "Stock Splits": [0, 0],
        },
        index=dates,
        dtype=float,
    )
    bar = raw.tail(1).copy()
    bar.loc[dates[-1], ["Close", "Adj Close"]] = [102, 101.5]
    return raw, bar


def test_blank_settlement_close_only():
    original, bar = samples()
    args = []
    result = complete_close(original, DAY, lambda **kw: args.append(kw) or bar)
    assert result.iloc[-1].Close == 102
    assert result.iloc[-1]["Adj Close"] == 101.5
    assert pd.isna(original.iloc[-1].Close)
    assert result.iloc[0].equals(original.iloc[0])
    assert len(args) == 1 and args[0]["start"] == DAY and args[0]["end"] == "2026-12-16"
    assert args[0]["interval"] == "1d" and args[0]["auto_adjust"] is False
    assert complete_close(result, DAY, lambda **kw: pytest.fail()) is result
    assert (
        complete_close(original, "2026-12-14", lambda **kw: pytest.fail()) is original
    )


@pytest.mark.parametrize(
    "field,value",
    [
        ("Open", 101.01),
        ("High", 104),
        ("Volume", 399),
        ("Low", 98.99),
        ("Close", 98),
        ("Adj Close", float("nan")),
        ("Adj Close", 0),
        ("Stock Splits", 2),
        ("Dividends", 0.5),
    ],
)
def test_disagreement_never_creates_a_repaired_close(field, value):
    frame, bar = samples()
    bar[field] = value
    assert complete_close(frame, DAY, lambda **kw: bar) is frame


@pytest.mark.parametrize(
    "wrong", ["old", "tomorrow", "double", "naive", "other_close", "null"]
)
def test_reject_misaligned_response(wrong):
    frame, bar = samples()
    if wrong == "old":
        bar.index = frame.index[:1]
    if wrong == "tomorrow":
        bar.index += pd.Timedelta(days=1)
    if wrong == "double":
        bar = pd.concat([bar, bar])
    if wrong == "naive":
        bar.index = bar.index.tz_localize(None)
    if wrong == "null":
        bar = None
    if wrong == "other_close":
        frame.loc[frame.index[-1], "Close"] = 103
    assert complete_close(frame, DAY, lambda **kw: bar) is frame


@pytest.mark.parametrize("opening,extreme", [(105.5, "High"), (98.5, "Low")])
def test_opening_auction_requires_separately_confirmed_daily_range(
    monkeypatch, opening, extreme
):
    raw, bar = samples()
    raw.loc[raw.index[-1], "Open"] = opening
    bar["Open"] = opening
    for proof in [
        None,
        {"open": opening, "close": 101, "low": 98.5, "high": 105.5},
        {"open": opening, "close": 102, "low": 98, "high": 106},
    ]:
        monkeypatch.setattr(
            public_sources, "exchange_candle", lambda t, day, confirmed=proof: confirmed
        )
        assert complete_close(raw, DAY, lambda **kw: bar, "TEST") is raw
    verified = {"open": opening, "close": 102, "low": 98.5, "high": 105.5}
    monkeypatch.setattr(public_sources, "exchange_candle", lambda t, day: verified)
    repaired = complete_close(raw, DAY, lambda **kw: bar, "TEST")
    assert repaired.iloc[-1][extreme] == opening
    assert repaired.attrs["opening_extreme"]["raw"] == raw.iloc[-1][extreme]
    assert repaired.iloc[-1].Close == 102


@pytest.mark.parametrize("swapped", [False, True])
def test_only_matching_macro_legs_are_repaired(swapped):
    raw, bar = samples()
    panel = pd.concat({"SPY": raw, "IEF": raw, "QQQ": raw}, axis=1)
    if swapped:
        panel = panel.swaplevel(axis=1)

    def ticker(t):
        def get(**kwargs):
            if t == "QQQ":
                raise TimeoutError
            return bar if t == "SPY" else bar.assign(Volume=50)

        return SimpleNamespace(history=get)

    fixed, tickers = complete_panel(panel, DAY, ticker)
    assert tickers == ["SPY"]
    key = ("Close", "SPY") if swapped else ("SPY", "Close")
    assert fixed[key].iloc[-1] == 102 and pd.isna(panel[key].iloc[-1])
    assert pd.isna(fixed[("Close", "IEF") if swapped else ("IEF", "Close")].iloc[-1])
