import sys
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def test_each_sweep_refreshes_membership_and_never_truncates(monkeypatch):
    from app import market_scanner as m
    from yfinance.data import YfData

    roster = {"NEW": {}, "NOQUOTE": {}}
    monkeypatch.setattr(m, "listed_equities", lambda: roster.copy())

    def q(t):
        return dict(
            symbol=t,
            regularMarketPrice=30,
            marketCap=500000000,
            averageDailyVolume3Month=100000,
            trailingPE=12,
            epsTrailingTwelveMonths=2,
            regularMarketTime=int(datetime.now(timezone.utc).timestamp()),
        )

    symbols = [f"S{i}" for i in range(40)]

    def screen(query, size, offset, **kwargs):
        return dict(
            total=len(symbols), quotes=[q(t) for t in symbols[offset : offset + 10]]
        )

    monkeypatch.setattr(m.yf, "screen", screen)
    monkeypatch.setattr(
        YfData,
        "get_raw_json",
        lambda self, *a, **kw: {
            "quoteResponse": {"result": [q(t) for t in roster if t != "NOQUOTE"]}
        },
    )
    one = m.scan_all_us_exchange_equities()
    assert one["pages_fetched"] == 4 and len(one["discovered_candidates"]) == 41
    assert one["decisions"]["NOQUOTE"]["status"] == "MISSING_QUOTE"
    roster.pop("NEW")
    roster["IPO"] = {}
    symbols.remove("S0")
    two = m.scan_all_us_exchange_equities()
    assert set(two["decisions"]) == set(symbols) | set(roster)
    assert (
        "NEW" not in two["decisions"]
        and two["decisions"]["IPO"]["status"] == "QUALIFIED"
    )


def test_batch_size_is_not_a_cap(monkeypatch):
    from app import market_scanner as m

    calls = []

    def fetch(self, t):
        calls.append(t)
        return SimpleNamespace(
            ticker=t,
            success=True,
            daily_bars=[dict(trade_date="2026-12-10")],
            financials_pit=[{}],
        )

    monkeypatch.setattr(m.YFinanceProvider, "fetch_ticker", fetch)
    monkeypatch.setattr(m, "_upsert_provider_result", lambda *args: None)
    result = m._ingest_live_market_batch(
        None, 5, [{"ticker": f"S{i}"} for i in range(33)]
    )
    assert len(set(calls)) == result["tickers_with_bars"] == 36


def test_forward_only_fills_after_observation_and_marks_gaps():
    from app.forward_research import replay

    def day(date, capture, op, low, close):
        return dict(
            date=date,
            captured_at=capture,
            bars={"A": {"open": op, "low": low, "close": close}},
            targets={"VALUE": [dict(ticker="A", sector="Tech", stop=93)]},
            scored=["A"],
        )

    observations = [
        day("2026-12-07", "2026-12-08T16:00:00Z", 100, 97, 100),
        day("2026-12-08", "2026-12-08T22:00:00Z", 100, 98, 100),
        day("2026-12-09", "2026-12-09T22:00:00Z", 100, 96, 100),
        day("2026-12-10", "2026-12-10T22:00:00Z", 85, 80, 86),
    ]
    result = replay(observations, "VALUE")
    assert len(result["trade_ledger"]) == 2 and result["closed_count"] == 1
    sell, buy = result["trade_ledger"]
    assert buy["trade_date"] == "2026-12-09" and sell["fill_price"] < 85
    assert (
        result["cash_balance"] == result["equity_mtm"] and result["win_rate_pct"] == 0
    )


def test_directory_keeps_all_venues_and_excludes_etfs_and_test_issues(monkeypatch):
    import io
    from app.listing_directory import listed_equities

    def read(url, timeout):
        header = (
            "Symbol|Security Name|Test Issue|ETF"
            if "nasdaqlisted" in url
            else "ACT Symbol|Security Name|Test Issue|ETF|Exchange"
        )
        rows = (
            ["NA|Nasdaq Co|N|N"]
            if "nasdaqlisted" in url
            else [
                "BRK.B|Class B|N|N|N",
                "PREF|Arca issuer|N|N|P",
                "NEW|New exchange|N|N|F",
                "TEST|Test|Y|N|A",
                "FUND|ETF|N|Y|Z",
            ]
        )
        return io.BytesIO(
            ("\n".join([header, *rows, "File Creation Time: 20261211"])).encode()
        )

    monkeypatch.setattr("urllib.request.urlopen", read)
    assert set(listed_equities()) == {"NA", "BRK-B", "PREF", "NEW"}


def test_timeout_fallback_is_bound_to_ticker_session_and_trade_date(tmp_path):
    from app.market_input_cache import MarketInputCache
    from app.providers.base import ProviderFetchResult

    now = datetime(2026, 12, 11, 17, tzinfo=timezone.utc)
    cache = MarketInputCache(tmp_path, now)
    result = ProviderFetchResult(
        "KLAC", True, "yfinance", "ok", {}, [{"trade_date": "2026-12-10"}], [{}]
    )
    cache.save(result, now)
    assert cache.load("KLAC", "2026-12-10")[1] == now.isoformat()
    assert (
        cache.load("AAPL", "2026-12-10") is None
        and cache.load("KLAC", "2026-12-09") is None
    )
    assert (
        MarketInputCache(tmp_path, now.replace(hour=22)).load("KLAC", "2026-12-10")
        is None
    )


def test_research_quotes_must_match_source_and_document():
    import json
    from app.ai_analyst import _filing_memo

    quote = "Our intellectual property is important to our business."
    memo = {
        "analysis": "待核實",
        "countercase": "競爭加劇",
        "citations": [
            {"url": "a", "quote": quote},
            {"url": "b", "quote": quote},
            {"url": "a", "quote": "An entirely unsupported quotation"},
        ],
    }
    body, verified = _filing_memo(json.dumps(memo), [{"url": "a", "excerpt": quote}])
    assert verified == [{"url": "a", "quote": quote}] and "反方觀點" in body


def test_archived_independent_evidence_keeps_dates_and_literals(tmp_path):
    from app.public_sources import saved_source, reconcile_filings

    assert not saved_source(tmp_path, "KLAC", "2026-12-09")
    source = saved_source(tmp_path, "KLAC", "2026-12-10")
    assert source["nasdaq_close"] == 136.25 and all(
        doc["date"] <= source["day"] for doc in source["filings"]
    )
    older = source["filings"]
    latest = [{**older[0], "excerpt": None}]
    assert (
        reconcile_filings(latest, older, source["day"])[0]["excerpt"]
        == older[0]["excerpt"]
    )


def test_timeout_retries_the_same_page_without_skipping_any_symbol(monkeypatch):
    from app import market_scanner as m

    attempts, waits = [], []
    symbols = ["AAA", "BBB", "CCC"]
    monkeypatch.setattr(m, "history_dir", lambda: None)
    monkeypatch.setattr(m, "listed_equities", lambda: dict.fromkeys(symbols, {}))
    monkeypatch.setattr(m.time, "sleep", waits.append)

    def page(query, size, offset, **kwargs):
        attempts.append(offset)
        if offset == 1 and attempts.count(1) == 1:
            raise TimeoutError()
        return dict(
            total=3,
            quotes=[
                dict(
                    symbol=symbols[offset],
                    regularMarketPrice=30,
                    marketCap=10000000,
                    regularMarketTime=1800000000,
                )
            ],
        )

    monkeypatch.setattr(m.yf, "screen", page)
    result = m.scan_all_us_exchange_equities()
    assert attempts == [0, 1, 1, 2] and waits == [1]
    assert result["pages_fetched"] == 3
    assert result["quote_repair"]["page_retries"] == 1
    assert result["quote_recovery"] is None
    assert set(result["decisions"]) == set(symbols)


def test_screener_gives_up_across_pages_and_never_uses_a_partial_list(monkeypatch):
    import pytest
    from app import market_scanner as m
    from app import session_quotes

    attempts, waits = [], []
    monkeypatch.setattr(m, "listed_equities", lambda: {"X": {}})
    monkeypatch.setattr(session_quotes, "recover_quotes", lambda *a: None)
    monkeypatch.setattr(m.time, "sleep", waits.append)

    def unavailable(query, size, offset, **kwargs):
        attempts.append(offset)
        if attempts.count(offset) == 1:
            raise TimeoutError()
        return dict(total=4, quotes=[dict(symbol=str(offset))])

    monkeypatch.setattr(m.yf, "screen", unavailable)
    with pytest.raises(TimeoutError):
        m.scan_all_us_exchange_equities()
    assert attempts == [0, 0, 1, 1, 2] and waits == [1, 2]


def test_screener_does_not_retry_throttling_or_validation_errors(monkeypatch):
    import pytest
    from app import market_scanner as m
    from app import session_quotes

    calls = []
    monkeypatch.setattr(m, "listed_equities", lambda: {"X": {}})
    monkeypatch.setattr(session_quotes, "recover_quotes", lambda *a: None)
    monkeypatch.setattr(m.time, "sleep", lambda _: pytest.fail("unexpected retry"))

    class Timeout(Exception):
        pass

    assert m._transient_screener_error(Timeout())
    busy = Timeout()
    busy.response = SimpleNamespace(status_code=503, headers={})
    assert m._transient_screener_error(busy)
    busy.response.headers["Retry-After"] = "45"
    quota = Timeout()
    quota.response = SimpleNamespace(status_code=429)
    denied = Timeout()
    denied.code = 403
    for error in (quota, denied, busy, Timeout("Too Many Requests"), ValueError()):

        def reject(*args, **kwargs):
            calls.append(True)
            raise error

        monkeypatch.setattr(m.yf, "screen", reject)
        with pytest.raises(type(error)):
            m.scan_all_us_exchange_equities()
    assert len(calls) == 5
