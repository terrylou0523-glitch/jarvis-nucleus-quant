import sys, json, gzip, sqlite3
from datetime import datetime, timezone
from types import SimpleNamespace
from pathlib import Path
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.data_services import Services
from app.providers.base import ProviderFetchResult
from app.providers.yfinance_provider import price_history
from app.market_input_cache import MarketInputCache
from app.sec_facts import extract, apply


def test_limit_stops_queue_and_probes(monkeypatch):
    from app import market_scanner as m

    calls = []
    delays = []

    def fetch(self, ticker):
        calls.append(ticker)
        return ProviderFetchResult(
            ticker, False, "yfinance", "HTTP 429 Too Many Requests"
        )

    monkeypatch.delenv("FMP_API_KEY", raising=False)
    monkeypatch.setattr(m.YFinanceProvider, "fetch_ticker", fetch)
    monkeypatch.setattr(m.time, "sleep", delays.append)
    results = m._ingest_live_market_batch(
        None, 100, [dict(ticker=f"T{i}") for i in range(97)]
    )
    assert len(calls) == 8 and delays == [60, 120]
    assert len(results["failures"]) == 100 and set(results["failures"].values()) == {
        "RATE_LIMITED_RETRY"
    }
    assert results["service_report"]["stats"]["deferred"] == 94


def test_recover_and_resume_queue(monkeypatch):
    from app import market_scanner as m

    calls = []

    def fetch(self, ticker):
        calls.append(ticker)
        if len(calls) <= 6:
            return ProviderFetchResult(ticker, False, "yfinance", "rate limited")
        return ProviderFetchResult(
            ticker, True, "yfinance", "ok", {}, [dict(trade_date="2026-12-11")], [{}]
        )

    monkeypatch.delenv("FMP_API_KEY", raising=False)
    monkeypatch.setattr(m.YFinanceProvider, "fetch_ticker", fetch)
    monkeypatch.setattr(m, "_upsert_provider_result", lambda *a: None)
    monkeypatch.setattr(m.time, "sleep", lambda n: None)
    results = m._ingest_live_market_batch(
        None, 100, [dict(ticker=f"T{i}") for i in range(20)]
    )
    assert (
        not results["failures"]
        and len(results["quote_dates"]) == 23
        and len(calls) == 29
    )


def test_daily_reservation_and_undated_quotes(monkeypatch, tmp_path):
    now = datetime(2026, 12, 12, tzinfo=timezone.utc)
    for name in ["FINNHUB_API_KEY", "ALPHA_VANTAGE_API_KEY", "FMP_API_KEY"]:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("TWELVE_DATA_API_KEY", "secret-test")
    monitor = Services(tmp_path, now)
    assert not monitor.reserve("FMP", 5)

    def response(*args, **kwargs):
        return SimpleNamespace(
            raise_for_status=lambda: None,
            json=lambda: dict(
                meta=dict(currency="USD", symbol="AAPL"),
                values=[dict(datetime="2026-12-10", close=50)],
            ),
        )

    monkeypatch.setattr("app.data_services.httpx.get", response)
    assert monitor.alternate_close("AAPL", "2026-12-11") == (None, None)
    assert monitor.alternate_close("AAPL", "2026-12-10") == (50, "Twelve Data")
    assert monitor.reserve("Twelve Data", 6)
    saved = json.dumps(monitor.summary())
    assert "secret-test" not in saved
    (tmp_path / "providers.json").write_text(saved)
    assert not Services(tmp_path, now).reserve("Twelve Data")
    assert Services(tmp_path, now.replace(day=13)).reserve("Twelve Data")


def test_overnight_and_split_invalidation(tmp_path):
    now = datetime(2026, 12, 11, 22, tzinfo=timezone.utc)
    bars = [
        dict(
            trade_date="2026-12-" + day,
            close_price=50,
            open_price=48,
            high_price=52,
            low_price=47,
            adj_close=50,
            volume=200,
        )
        for day in ("10", "11")
    ]
    result = ProviderFetchResult("ABC", True, "yfinance", "ok", {}, bars, [{}])
    MarketInputCache(tmp_path, now).save(result, now)
    after = now.replace(day=12, hour=8)
    assert MarketInputCache(tmp_path, after, "2026-12-11").load("ABC", "2026-12-11")
    cache = MarketInputCache(tmp_path, now.replace(day=14), "2026-12-14")
    assert not cache.load("ABC", "2026-12-14")
    assert cache.previous("ABC").daily_bars == bars
    recent = pd.DataFrame(
        {
            "Open": [48, 50],
            "Low": [47, 48],
            "High": [52, 56],
            "Close": [50, 55],
            "Adj Close": [50, 55],
            "Volume": [200, 300],
        },
        index=pd.to_datetime(["2026-12-11", "2026-12-14"]),
    )
    ticker = SimpleNamespace(
        history=lambda **args: recent if "start" in args else "reload"
    )
    combined, hit = price_history(ticker, result, "2026-12-14")
    assert hit and list(combined.Close) == [50, 50, 55]
    recent["Stock Splits"] = [0, 2]
    assert price_history(ticker, result, "2026-12-14") == ("reload", False)
    recent["Stock Splits"] = 0
    recent["Adj Close"] = [45, 55]
    assert price_history(ticker, result, "2026-12-14") == ("reload", False)


def test_sec_as_filed_ytd_only():
    q = ["2026-09-30", "2026-11-01", "10-Q"]
    fy = ["2025-12-31", "2026-02-01", "10-K"]
    index = dict(cik=5, reports=[q, fy])
    values = [
        dict(start=start, end=end, val=value, filed=report[1], form=report[2])
        for start, end, value, report in [
            ("2025-01-01", fy[0], 100, fy),
            ("2026-01-01", q[0], 90, q),
            ("2025-01-01", "2025-09-30", 70, q),
            ("2026-01-01", q[0], 500, ["", "2027-01-01", "10-Q"]),
        ]
    ]
    raw = dict(
        cik=5,
        facts={
            "us-gaap": {
                tag: dict(units=dict(USD=values))
                for tag in [
                    "Revenues",
                    "NetIncomeLoss",
                    "NetCashProvidedByUsedInOperatingActivities",
                ]
            }
        },
    )
    rows = extract(raw, index, "2026-11-02")
    assert rows[0]["fields"]["cfo"] == 120
    assert extract(raw, index, "2026-10-31")[0]["end"] == fy[0]
    stmt = dict(
        period_type="TTM", period_end_date=q[0], filing_date=q[1], revenue=121, cfo=1
    )
    result = SimpleNamespace(security=dict(currency="USD"), financials_pit=[stmt])
    assert not apply(result, rows, "2026-10-31")
    assert apply(result, rows, "2026-11-02") and stmt["cfo"] == 120
    values.pop(2)
    assert extract(raw, index, "2026-11-02")[0]["end"] == fy[0]


def test_ledger_unpriced_stale_symbol(tmp_path):
    from app.market_ledger import publish_health

    audit = dict(
        service_report={"stats": {}},
        session_confirmed=True,
        decisions={"A": dict(status="STALE_QUOTE", quote_time=1600000000, price=70)},
        full_market_funnel=dict(total_evaluated=0),
        status_counts={},
        qualified_outcomes={},
        entry_ready=False,
    )
    scan = dict(
        as_of_date="2026-12-11",
        completed_at="2026-12-12T02:00:00Z",
        full_market_audit=audit,
    )
    publish_health(tmp_path, scan, {})
    db = sqlite3.connect(":memory:")
    db.deserialize(
        gzip.decompress((tmp_path / "history/market/2026-12-11.sqlite.gz").read_bytes())
    )
    assert db.execute("SELECT ticker,price FROM market").fetchall() == [("A", None)]
    db.close()

    def market_index(confirmed):
        audit["session_confirmed"] = confirmed
        row = dict(price=150, iv_base=130, quote_hold=False, financial_hold=False,
                   quote_date=scan["as_of_date"], unrelated_private_field="never export")
        publish_health(tmp_path, scan, {key: {"row": {**row, **extra}} for key, extra in {
            "NVDA": {}, "KLAC": dict(quote_hold=True), "OLD": dict(quote_date="2025-01-01"),
            "AAPL": dict(financial_hold=True)}.items()})
        return json.loads((tmp_path / "history/research-index.json").read_text())["stocks"]

    assert market_index(True) == {"NVDA": {"close": 150, "iv": 130},
                                  "AAPL": {"close": 150, "iv": None}}
    assert market_index(False) == {}
