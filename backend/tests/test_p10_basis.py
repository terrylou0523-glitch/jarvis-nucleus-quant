"""The primary close can be reconciled without splicing two return sources."""

import sqlite3
from datetime import UTC, datetime

import pytest
from app import (
    filing_index,
    market_policy,
    public_sources,
    sec_facts,
)
from app import market_scanner as scanner
from app.market_input_cache import MarketInputCache
from app.p10_market import acquire, db_prices
from app.p10_tracking import corroborate, dates_through, screen, verify_closes, when
from app.providers.base import ProviderFetchResult

DAY = "2026-12-14"
OBSERVED = datetime(2026, 12, 14, 22, 0, tzinfo=UTC)


@pytest.mark.parametrize("auction", [False, True])
def test_cached_raw_and_primary_quoted_prices_remain_distinct(
    monkeypatch, tmp_path, auction
):
    calls = []
    received = []

    def fetch(self, symbol):
        calls.append(symbol)
        return ProviderFetchResult(
            symbol,
            True,
            "yfinance",
            "ok",
            {},
            [
                {
                    "trade_date": DAY,
                    "ticker": symbol,
                    "open_price": 99,
                    "close_price": 100.0,
                    "adj_close": 90.0,
                    "low_price": 98,
                    "high_price": 100 if auction else 103,
                    "market_cap": 50000.0,
                }
            ],
            # Test price-cache reuse with a complete statement. Missing filing
            # dates intentionally trigger the separate financial refresh.
            [{"period_end_date": "2026-09-30", "filing_date": "2026-11-10",
              "available_date": "2026-11-10", "period_type": "TTM"}],
        )

    monkeypatch.setenv("SCAN_INPUT_CACHE", str(tmp_path))
    monkeypatch.delenv("FMP_API_KEY", raising=False)
    monkeypatch.setattr(scanner, "_now_utc", lambda: OBSERVED)
    monkeypatch.setattr(scanner, "history_dir", lambda: None)
    monkeypatch.setattr(scanner, "waiting_counts", dict)
    monkeypatch.setattr(scanner, "refresh_index", lambda *a: {})
    monkeypatch.setattr(scanner, "reconcile_dates", lambda *a: None)
    monkeypatch.setattr(scanner, "supplement_filing", lambda *a: None)
    monkeypatch.setattr(filing_index, "restore_annual_rows", lambda *a: [])
    monkeypatch.setattr(market_policy, "reusable_statements", lambda *a: {})
    monkeypatch.setattr(sec_facts, "enrich", lambda *a: {})
    monkeypatch.setattr(scanner.YFinanceProvider, "fetch_ticker", fetch)
    monkeypatch.setattr(public_sources, "exchange_close", lambda t, d: 100.04)
    monkeypatch.setattr(
        scanner,
        "_upsert_provider_result",
        lambda conn, x: received.append(x.daily_bars[-1]),
    )
    for i in (0, 1):
        screen = {
            "listing": {"listing_symbol": "AAPL"},
            "price": 100,
            "open": 99,
            "low": 98,
            "high": 100.04,
            "currency": "USD",
            "quote_time": OBSERVED.timestamp() - 3600,
        }
        scan = scanner._ingest_live_market_batch(
            None, 100, [], session=DAY, screen_rows={"AAPL": screen}
        )
        if auction:
            assert scan["close_range_repairs"]["AAPL"]["original"] == 100
            assert scan["quote_holds"] == {"KLAC": True, "NVDA": True}
        else:
            assert not scan["close_range_repairs"] and not scan["quote_holds"]
        assert len(scan["cached_inputs"]) == 3 * i
        assert scan["provider_prices"]["AAPL"] == 100
        assert scan["provider_closes"]["AAPL"] == [100, 90]
        assert scan["official"]["AAPL"] == 100.04
        bar = next(b for b in received[-3:] if b["ticker"] == "AAPL")
        assert bar["close_price"] == 100.04
        assert bar["high_price"] == (100.04 if auction else 103)
        assert bar["adj_close"] == pytest.approx(90.036)
        assert bar["market_cap"] == pytest.approx(50020)
        raw = (
            MarketInputCache(tmp_path, OBSERVED, DAY)
            .load("AAPL", DAY)[0]
            .daily_bars[-1]
        )
        assert (
            raw["close_price"] == 100
            and raw["high_price"] == (100 if auction else 103)
            and raw["adj_close"] == 90
            and raw["market_cap"] == 50000
        )
    assert len(calls) == 3


def test_a_one_day_replacement_can_change_ranks_and_is_never_mixed_into_returns():
    days = dates_through(DAY)
    symbols = [("AAA", "1", 500, 332.67), ("BBB", "2", 490, 218.62)]
    meta = {
        "quote_dates": {"AAA": DAY, "BBB": DAY},
        "official": {"AAA": 332.63},
        "provider_prices": {"AAA": 332.67},
        "provider_closes": {"AAA": [332.67, 332.67]},
    }
    with sqlite3.connect(":memory:") as db:
        db.execute(
            "CREATE TABLE daily_market_data (ticker,trade_date,close_price,adj_close,volume)"
        )
        for t, base, end in (("AAA", 295.9397, 332.67), ("BBB", 194.4884, 218.62)):
            for j, d in enumerate(days):
                price = base * (end / base) ** ((j - (len(days) - 127)) / 126)
                price = meta["official"].get(t, end) if d == DAY else price
                db.execute(
                    "INSERT INTO daily_market_data VALUES(?,?,?,?,1)",
                    (t, d, price, price),
                )
        bars, stats = acquire(
            db,
            ["AAA", "BBB"],
            days,
            meta,
            None,
            lambda *_: pytest.fail("unnecessary fetch"),
        )
        assert stats["reused"] == 2 and bars["AAA"][DAY] == [332.67, 332.67]
        result, names = screen(DAY, days, symbols, bars)
        assert names == ["AAA", "BBB"] and result["shortlist"][0][
            "momentum"
        ] == pytest.approx(332.67 / 295.9397 - 1)
        bars["AAA"][DAY] = [332.63, 332.63]
        assert screen(DAY, days, symbols, bars)[1] == ["BBB", "AAA"]
        for broken in (
            {},
            {"AAA": [332.67, 331.8]},
            {"AAA": [332.63, 332.63]},
            {"AAA": [332.67, None]},
        ):
            assert (
                db_prices(db, ["AAA"], days, dict(meta, provider_closes=broken)) == {}
            )


def test_timely_official_and_provider_must_agree_without_retry():
    close = when(DAY)[0].timestamp()
    audit = {
        "decisions": {"ABC": {"quote_time": close, "price": 100.0, "currency": "USD"}},
        "provider_prices": {"ABC": 100.0},
        "official": {"ABC": 100.03},
    }
    for official, ok in [(100.03, True), (101.0, False)]:
        audit["official"]["ABC"] = official
        proofs, held, attempts = verify_closes(
            audit, DAY, ["ABC"], {}, lambda *_: pytest.fail("no duplicate lookup")
        )
        bars = {"ABC": {DAY: [100.0, 90.0]}}
        good = corroborate(bars, DAY, proofs, held)
        assert bool(good) == bool(bars) == ok and not attempts
        if ok:
            assert (
                good["ABC"]["daily_close"] == 100
                and good["ABC"]["exchange_close"] == 100.03
            )
            assert not good["ABC"]["retry"] and bars["ABC"][DAY][1] == 90.0
