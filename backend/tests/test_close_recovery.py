"""Full-market screening must not trade coverage against dated evidence."""

import gzip
import json
from datetime import datetime
from types import SimpleNamespace

import pandas as pd
import pytest
from app.market_policy import reusable_statements
from app.providers import yfinance_provider as yahoo
from app.scan_archive import can_finish_observation
from app.screen_metadata import same_session_info, snapshot


def stamp(instant):
    return int(datetime.fromisoformat(instant).timestamp())


def inputs():
    previous = SimpleNamespace(
        ticker="COMP",
        source="yfinance",
        security={
            "ticker": "COMP",
            "company_name": "Company",
            "exchange": "NMS",
            "currency": "USD",
            "gics_sector": "Energy",
            "gics_industry": "Gas",
            "eps_forward": 2.0,
            "eps_period": stamp("2027-12-31T00:00:00Z"),
        },
        daily_bars=[{"trade_date": "2026-12-14", "market_cap": 70_000_000}],
    )
    quote = snapshot(
        {
            "symbol": "COMP",
            "currency": "USD",
            "financialCurrency": "USD",
            "shortName": "Company",
            "exchange": "NMS",
            "regularMarketPrice": 100,
            "sharesOutstanding": 1_000_000,
            "marketCap": 100_000_000,
            "regularMarketTime": stamp("2026-12-15T21:00:01Z"),
            "earningsTimestampStart": stamp("2027-01-14T13:00:00Z"),
            "epsForward": 2.0,
            "other_unrelated_field": True,
        }
    )
    return quote, previous


@pytest.mark.parametrize(
    "change",
    [
        {"financialCurrency": "CAD"},
        {"currency": "EUR"},
        {"marketCap": 100_000},
        {"regularMarketPrice": 99},
        {"regularMarketPrice": float("nan")},
        {"symbol": "OTHER"},
        {"shortName": "New Issuer"},
        {"exchange": "NYQ"},
        {"epsForward": 2.1},
        {"regularMarketTime": stamp("2026-12-14T21:00:00Z")},
        {"regularMarketTime": stamp("2026-12-15T20:55:00Z")},
        {"regularMarketTime": stamp("2026-12-15T22:01:00Z")},
        {"regularMarketTime": None},
        {"regularMarketTime": 10**25},
    ],
)
def test_unknown_currency_stale_changed_or_conflicting_requires_full_query(change):
    quote, previous = inputs()
    now = datetime.fromisoformat("2026-12-15T22:00:00Z")
    assert (
        same_session_info({**quote, **change}, previous, "2026-12-15", 100, now) is None
    )


def test_only_current_profile_metadata_can_avoid_redundant_requests(monkeypatch):
    q, previous = inputs()
    clock = pd.Timestamp("2026-12-15T18:00:00-05:00")
    monkeypatch.setattr(pd.Timestamp, "now", lambda tz: clock.tz_convert(tz))
    assert "other_unrelated_field" not in q
    dates = pd.date_range("2026-12-14", periods=2, tz="America/New_York")
    frame = pd.DataFrame(
        {
            "Open": [70, 98],
            "High": [71, 101],
            "Low": [69, 97],
            "Close": [70, 100],
            "Adj Close": [70, 100],
            "Volume": [130, 230],
        },
        index=dates,
    )
    calls = []

    class Stock:
        @property
        def info(self):
            calls.append("info")
            return dict(q, sector="Energy", industry="Gas")

    def fresh_close(*_):
        calls.append("bars")
        return frame.copy(), True

    monkeypatch.setattr(yahoo.yf, "Ticker", lambda _: Stock())
    monkeypatch.setattr(yahoo, "price_history", fresh_close)
    monkeypatch.setattr(yahoo, "_benchmark_returns", lambda _: pd.Series(dtype=float))
    source = yahoo.YFinanceProvider()
    source.session = "2026-12-15"
    source.previous = lambda _: previous
    source.screen_quotes = {"COMP": q}
    source.filing_dates = {"COMP": {"checked": source.session, "reports": []}}
    source.verified_statements = {
        "COMP": [
            {
                "period_end_date": "2026-09-30",
                "filing_date": "2026-11-03",
                "available_date": "2026-11-03",
                "period_type": "TTM",
                "shares_diluted": 1_000_000,
            }
        ]
    }
    data = source.fetch_ticker("COMP")
    assert data.success, data.message
    assert calls == ["bars"]
    assert data.security["screen_metadata"] and data.security["eps_forward"] == 2.0
    assert data.daily_bars[-1]["close_price"] == 100
    assert data.daily_bars[-1]["market_cap"] == 100_000_000
    assert data.daily_bars[-1]["days_to_earnings"] == 30
    q["epsForward"] = 2.1
    data = source.fetch_ticker("COMP")
    assert calls == ["bars", "bars", "info"] and not data.security["screen_metadata"]
    q["epsForward"] = 2.0
    source.filing_dates["COMP"]["checked"] = "2026-12-14"
    source.fetch_ticker("COMP")
    assert calls[-2:] == ["bars", "info"]


@pytest.mark.parametrize("event", ["10-Q/A", "6-K"])
def test_amendments_do_not_silently_reuse_prior_financials(
    tmp_path, monkeypatch, event
):
    monkeypatch.setenv("SCAN_PENDING_PATH", str(tmp_path / "pending.json"))
    folder = tmp_path / "scans"
    folder.mkdir()
    statement = {"period_end_date": "2026-09-30", "period_type": "TTM"}
    data = {"date": "2026-12-14", "financials": {"COMP": [statement]}}
    (folder / "scan.json.gz").write_bytes(gzip.compress(json.dumps(data).encode()))
    filing = {
        "checked": "2026-12-15",
        "reports": [["2026-09-30", "2026-11-03", "10-Q"]],
    }
    assert "COMP" in reusable_statements("2026-12-15", {"COMP": filing})
    filing["events"] = [["2026-12-15", event]]
    assert not reusable_statements("2026-12-15", {"COMP": filing})


def test_only_incomplete_observation_can_be_replaced_before_next_nyse_open():
    prior = {
        "date": "2026-12-15",
        "ready": False,
        "captured_at": "2026-12-15T23:23:31Z",
    }
    scan = {
        "as_of_date": prior["date"],
        "started_at": "2026-12-16T03:07:00Z",
        "completed_at": "2026-12-16T03:14:01Z",
    }
    assert can_finish_observation(prior, scan, True)
    assert not can_finish_observation(prior, scan, False)
    assert not can_finish_observation(dict(prior, ready=True), scan, True)
    for completed in (
        "2026-12-16T14:30:00Z",
        "2026-12-16T15:00:00Z",
        "bad",
        "2026-12-16T03:06:00Z",
    ):
        assert not can_finish_observation(
            prior, dict(scan, completed_at=completed), True
        )
    # Friday half day followed by a weekend.
    prior.update(date="2026-11-27", captured_at="2026-11-27T18:37:00Z")
    scan.update(
        as_of_date=prior["date"],
        started_at="2026-11-27T21:42:00Z",
        completed_at="2026-11-30T14:29:59Z",
    )
    assert can_finish_observation(prior, scan, True)


def test_auction_uses_actual_half_day_close_and_rejects_holidays():
    quote, previous = inputs()
    previous.daily_bars[-1]["trade_date"] = "2026-12-23"
    now = datetime.fromisoformat("2026-12-24T23:00:00Z")
    quote["regularMarketTime"] = stamp("2026-12-24T18:00:01Z")
    assert same_session_info(quote, previous, "2026-12-24", 100, now)
    quote["regularMarketTime"] = stamp("2026-12-24T21:00:00Z")
    assert same_session_info(quote, previous, "2026-12-24", 100, now) is None
    quote["regularMarketTime"] = stamp("2026-12-25T21:00:00Z")
    assert (
        same_session_info(
            quote,
            previous,
            "2026-12-25",
            100,
            datetime.fromisoformat("2026-12-25T23:00:00Z"),
        )
        is None
    )


@pytest.mark.parametrize(
    "change",
    [
        {},
        {"low": 99.96},
        {"high": 100.8},
        {"open": 100.09},
        {"price": 100.04},
        {"price": float("nan")},
        {"listing": None},
        {"listing": {"listing_symbol": "OTHER"}},
        {"currency": "EUR"},
        {"quote_time": stamp("2026-12-14T21:00:00Z")},
        {"quote_time": stamp("2026-12-15T20:59:59Z")},
        {"quote_time": stamp("2026-12-15T21:05:01Z")},
        {"chart_attempted": True},
        {"restored_fields": {"price": "chart"}},
    ],
)
def test_out_of_range_close_requires_a_separate_matching_extreme(change):
    from app.screen_metadata import closing_extreme

    now = datetime.fromisoformat("2026-12-15T22:00:00Z")
    bar = {
        "ticker": "COMP",
        "trade_date": "2026-12-15",
        "open_price": 100.1,
        "close_price": 100,
        "low_price": 99.98,
        "high_price": 101,
    }
    quote = {
        "listing": {"listing_symbol": "COMP"},
        "price": 100,
        "currency": "USD",
        "open": 100.1,
        "low": 99.95,
        "high": 101,
        "quote_time": stamp("2026-12-15T21:00:01Z"),
    }
    quote.update(change)
    original = dict(bar)
    proof = closing_extreme("COMP", bar, quote, "2026-12-15", 99.95, now)
    assert original == bar
    if change:
        assert proof is None
    else:
        assert proof["field"] == "low_price" and proof["corrected"] == 99.95
        assert proof["original"] == 99.98
        assert (
            closing_extreme("COMP", bar, dict(quote, low=99), "2026-12-15", 99, now)
            is None
        )
        assert closing_extreme("COMP", bar, quote, "2026-12-14", 99.95, now) is None
        assert closing_extreme("COMP", bar, quote, "2026-12-15", 99.94, now) is None
        assert (
            closing_extreme(
                "COMP",
                bar,
                quote,
                "2026-12-15",
                99.95,
                datetime.fromisoformat("2026-12-15T21:00:00Z"),
            )
            is None
        )
