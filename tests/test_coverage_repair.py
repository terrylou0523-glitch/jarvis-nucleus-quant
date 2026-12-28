"""Exercise the admission boundary with offline data, no model calls or quotes."""
from datetime import UTC, date, datetime
from pathlib import Path
import json
import sys
from types import SimpleNamespace

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from app import edgar_daily, filing_snapshot
from app.disclosures import eligible
from app.market_input_cache import current_statement, verified_replacement
from app.providers.yfinance_provider import _trailing_statements
from app.scan_clock import receipt

DAY = "2026-12-24"
NOW = datetime(2026, 12, 28, 8, tzinfo=UTC)


def statement(end="2026-09-30", filing="2026-11-02", **kw):
    return dict(period_type="TTM", period_end_date=end, filing_date=filing,
                available_date=kw.pop("available_date", filing), **kw)


def result(row, ticker="EX", day=DAY, currency="USD"):
    return SimpleNamespace(ticker=ticker, success=True, daily_bars=[{"trade_date": day}],
                           security={"currency": currency}, financials_pit=[row])


@pytest.mark.parametrize("bad", [
    statement(filing=None, available_date="2026-11-02"),
    statement(end="2026-02-28"), statement(available_date="2026-12-28"),
    statement(filing="2026-09-26"), statement(filing="2026-11-02", available_date="2026-11-01")
])
def test_old_unavailable_and_unfiled_need_refresh(bad):
    assert current_statement(result(bad), DAY, None) is None


def test_refresh_cannot_move_backwards_or_use_stale_bars():
    old = result(statement(end="2026-06-30", filing="2026-08-03"))
    assert not current_statement(old, DAY, "2026-09-30")
    assert verified_replacement(old, result(statement()), DAY, "2026-09-30")
    for kw in [dict(ticker="OTHER"), dict(day="2026-12-23"), dict(currency="EUR")]:
        assert not verified_replacement(old, result(statement(), **kw), DAY, "2026-09-30")
    assert not verified_replacement(result(statement()), old, DAY, None)
    assert not verified_replacement(old, old, DAY, "2026-09-30")


def test_newer_quarters_must_reconcile_or_previous_period_is_retained():
    ds = pd.to_datetime(["2026-10-31", "2026-07-31", "2026-04-30", "2026-01-31"])
    ticker = SimpleNamespace(
        quarterly_balance_sheet=pd.DataFrame([[1]*4], columns=ds),
        ttm_income_stmt=pd.DataFrame([[70]], columns=ds[1:2], index=["Total Revenue"]),
        ttm_cash_flow=pd.DataFrame([[30]], columns=ds[1:2], index=["Operating Cash Flow"]),
        quarterly_income_stmt=pd.DataFrame([[21,22,23,24], [4,6,8,10]], columns=ds,
                                           index=["Total Revenue", "Diluted Average Shares"]),
        quarterly_cashflow=pd.DataFrame([[8,7,6,5]], columns=ds, index=["Operating Cash Flow"]))
    inc, _, cash = _trailing_statements(ticker)
    assert list(inc.columns) == [ds[0], ds[1]]
    assert inc.loc["Total Revenue", ds[0]] == 90
    assert inc.loc["Diluted Average Shares", ds[0]] == 7
    assert cash.loc["Operating Cash Flow", ds[0]] == 26
    ticker.quarterly_cashflow.loc["Operating Cash Flow",ds[1]] = float("nan")
    assert _trailing_statements(ticker)[0].equals(ticker.ttm_income_stmt)
    ticker.quarterly_cashflow = ticker.quarterly_cashflow.drop(columns=ds[1])
    assert _trailing_statements(ticker)[0].equals(ticker.ttm_income_stmt)


def test_review_checks_observation_identity_and_future_events(tmp_path):
    raw = json.dumps({"cik": "0000123", "tickers": ["EX"], "filings": {"recent": {
        "filingDate": ["2026-12-28", "2026-12-22", "2026-11-05"],
        "form": ["10-Q", "6-K", "10-Q"], "reportDate": ["2026-11-30", "", "2026-09-30"]
    }}}).encode()
    for t, cik in [("EX", 999), ("BAD", 123)]:
        with pytest.raises(ValueError):
            filing_snapshot.capture(t, cik, raw, NOW, DAY)
    record = filing_snapshot.capture("EX", 123, raw, NOW, DAY)
    assert record["reports"] == [["2026-09-30","2026-11-05","10-Q"]]
    assert record["events"] == [["2026-12-22","6-K"]]
    path = tmp_path / "snapshot"
    path.write_text(json.dumps(dict(session=DAY, records={"EX":record})))
    for cik, day, clock in [(999, DAY, NOW),(123,"2026-12-23", NOW),
                             (123,DAY,datetime(2026,12,27,tzinfo=UTC))]:
        data = {}
        filing_snapshot.merge_snapshot(data, ["EX"], {"EX":cik}, day, path, clock)
        assert not data
    data = {}
    filing_snapshot.merge_snapshot(data, ["EX"], {"EX":123}, "2026-12-28", path, NOW)
    assert data["EX"]["checked"] == DAY
    item = dict(observed="2026-12-11", cik=123, end="2026-09-30")
    assert not eligible(item, data["EX"], DAY)
    assert not eligible(item, data["EX"], "2026-12-28")


def test_reference_reconciles_against_seed_issuer_and_bounds():
    records = json.loads(filing_snapshot.SEED.read_text())["records"]
    tab = {}
    filing_snapshot.merge_snapshot(tab, records, {t:d["cik"] for t,d in records.items()},
                                   DAY, now=datetime(2027,1,1,tzinfo=UTC))
    assert tab == records and len(tab) > 0
    assert all(row["reports"] and row["checked"] == DAY for row in tab.values())


@pytest.mark.parametrize("start,day,wanted", [(23,24,[23,22]), (24,28,[28,23])])
def test_edgar_closed_day_never_invents_an_empty_index(start, day, wanted):
    requests = []
    def get(url, limit):
        requests.append(url)
        if url.endswith("index.json"):
            return json.dumps({"directory":{"item":[{"name":f"{s}.202612{d}.{ext}","size":"1 KB"}
                for d in wanted for s,ext in [("master","idx"),("index","json")]]}}).encode()
        n = int(url.split(".")[-2][-2:])
        stamp = f"202612{n}"
        name = "edgar/data/123/0000000123-26-000123.txt"
        if url.endswith(".json"):
            return json.dumps([dict(cik="123", formType="10-Q", dateFiled=stamp, fileName=name)]).encode()
        return (f"Daily Index of EDGAR Dissemination Feed\nLast Data Received: Dec {n}, 2026\n"
                f"\n\n\nCIK|Company Name|Form Type|Date Filed|File Name\n---\n123|Co|10-Q|{stamp}|{name}").encode()
    changed, files = edgar_daily.verified_days(date(2026,12,start), date(2026,12,day), get)
    assert changed == {"123"}
    assert [d["day"] for d in files] == [f"2026-12-{n}" for n in wanted]
    assert len(requests) == 5


def test_report_preserves_denominators_and_keeps_hold_when_a_group_is_short():
    group = dict(companies=9,company_scored=7,scored=98,count=100,remaining=2)
    audit = dict(groups={"VALUE_DISCOVERY":group}, session_confirmed=True,
                 ranking_ready=False, quote_reference_session=DAY, qualified_outcomes={"DATA_PENDING":2})
    run = dict(started_at=DAY+"T19:01:00Z", completed_at=DAY+"T19:10:00Z",universe_scope="US_FULL_MARKET")
    output = receipt(dict(as_of_date=DAY,full_market_audit=audit,scanner_status={"latest_run":run}),
                     "push",{},1,DAY)
    assert not output["ready"] and output["coverage"]["VALUE_DISCOVERY"] == group
    assert output["unscored"] == {"DATA_PENDING":2}


@pytest.mark.parametrize("valid", [False, True])
def test_live_batch_retries_only_pending_cache_and_protects_valid_prices(monkeypatch, valid):
    from app import market_scanner as m, sec_facts
    from app.providers.base import ProviderFetchResult
    held, fetched, saved = {}, [], []
    def sample(symbol, row, day=DAY):
        return ProviderFetchResult(symbol, True, "yfinance", "", security={"currency":"USD"},
                                   daily_bars=[dict(trade_date=day)], financials_pit=[row])
    def cached(self, t, day):
        row = statement(filing=None, available_date="2026-12-04") if t == "EX" else statement()
        return sample(t, row), "2026-12-24T22:00:00Z"
    def fresh(self, t):
        fetched.append(t)
        return sample(t, statement(), DAY if valid else "2026-12-23")
    monkeypatch.delenv("SCAN_PENDING_PATH", raising=False)
    monkeypatch.delenv("SCAN_INPUT_CACHE", raising=False)
    monkeypatch.setattr(m, "_now_utc", lambda: NOW)
    monkeypatch.setattr(m, "refresh_index", lambda *a: {})
    monkeypatch.setattr(m, "supplement_filing", lambda *a: None)
    monkeypatch.setattr(m.MarketInputCache, "load", cached)
    monkeypatch.setattr(m.MarketInputCache, "save", lambda self,r,dt: saved.append(r.ticker))
    monkeypatch.setattr(m.YFinanceProvider, "fetch_ticker", fresh)
    monkeypatch.setattr(m, "_upsert_provider_result", lambda c,r: held.update({r.ticker:r}))
    monkeypatch.setattr(sec_facts, "enrich", lambda *a: {})
    result = m._ingest_live_market_batch(None,25,[{"ticker":"EX","tag":"DUAL_DISCOVERY"}],session=DAY)
    assert fetched == ["EX"]
    assert saved == (["EX"] if valid else [])
    assert ("EX" in result["cached_inputs"]) != valid
    assert held["EX"].daily_bars[-1]["trade_date"] == DAY
    assert bool(held["EX"].financials_pit[0]["filing_date"]) == valid


def test_reviewed_statements_are_not_backdated_and_require_a_close_recheck():
    from app.disclosures import reviewed_statements
    assert not reviewed_statements(DAY, {})
    session = "2026-12-28"
    rows = reviewed_statements(session, {})
    assert len(rows) == 46 and sum(len(r["rows"]) for r in rows.values()) == 253
    for ticker, item in rows.items():
        assert all(r["available_date"] == session and r["ticker"] == ticker for r in item["rows"])
        report = [item["end"],item["filed"],item["form"]]
        issuer = dict(cik=item["cik"], checked=session, events=[], reports=[report])
        assert eligible(item,issuer,session)
        assert not eligible(item,dict(issuer, checked=DAY),session)
        assert not eligible(item,dict(issuer, cik=0),session)
        assert not eligible(item,dict(issuer, events=[[session,"10-Q/A"]]),session)
        assert not eligible(item,dict(issuer, reports=[report,[item["end"],session,"10-K"]]),session)
        assert not eligible(item,{},session)
        assert not eligible(item,issuer,DAY)
