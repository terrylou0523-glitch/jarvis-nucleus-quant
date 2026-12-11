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
