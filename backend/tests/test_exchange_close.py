"""Dated Nasdaq prices, no network or real account is involved."""

import json
from datetime import UTC, datetime
from urllib.error import HTTPError

import pytest

from app import public_sources as prices

DAY = "2026-12-14"
ROW = {
    "date": "12/14/2026",
    "open": "$339.725",
    "high": "$340.46",
    "low": "$331.28",
    "close": "$332.67",
}


@pytest.fixture(autouse=True)
def market_clock(monkeypatch):
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 12, 24, 18, 1, tzinfo=UTC).astimezone(tz)

    monkeypatch.setattr(prices, "datetime", Clock)


def response(symbol="AAPL", rows=(ROW,)):
    return json.dumps(
        {"data": {"symbol": symbol, "tradesTable": {"rows": rows}}}
    ).encode()


def use_history(monkeypatch, root):
    monkeypatch.setenv("SCAN_PENDING_PATH", str(root / "pending.json"))
    return root / "sources" / "nasdaq" / DAY / "AAPL.json"


def test_provisional_reference_yields_to_confirmed_session_then_caches(
    monkeypatch, tmp_path
):
    dest = use_history(monkeypatch, tmp_path)
    calls = []

    def download(url, limit):
        calls.append(url)
        if len(calls) == 1:
            return response(rows=[{**ROW, "date": "12/11/2026"}])
        return response()

    monkeypatch.setattr(prices, "download", download)
    assert prices.exchange_close("AAPL", DAY) == 332.63
    assert not dest.exists()
    assert prices.exchange_close("AAPL", DAY) == 332.67
    assert json.loads(dest.read_text())["row"] == ROW
    assert prices.exchange_close("AAPL", DAY) == 332.67
    assert len(calls) == 2 and all("historical" in url for url in calls)
    dest.write_text("{")
    assert prices.exchange_close("AAPL", DAY) == 332.67
    assert len(calls) == 3
    monkeypatch.delenv("SCAN_PENDING_PATH")
    assert prices.exchange_close("AAPL", DAY) == 332.63
    assert len(calls) == 3


@pytest.mark.parametrize(
    "raw",
    [
        response("OTHER"),
        response(rows=[ROW, ROW]),
        response(rows=[{**ROW, "low": "$338.10"}]),
        response(rows=[{**ROW, "high": "$339.50"}]),
        response(rows=[{**ROW, "close": "$Infinity"}]),
        response(rows=[{**ROW, "close": "$332,67"}]),
        response(rows=[{**ROW, "open": "$-9.0"}]),
        response(rows=[{**ROW, "date": "12/15/2026"}]),
        response(rows=None),
        b'{"data":null}',
    ],
)
def test_wrong_or_ambiguous_data_cannot_replace_earlier_evidence(
    monkeypatch, tmp_path, raw
):
    dest = use_history(monkeypatch, tmp_path)
    monkeypatch.setattr(prices, "download", lambda *a: raw)
    assert prices.exchange_close("AAPL", DAY) == 332.63
    assert not dest.exists()


def test_throttle_stops_the_second_request(monkeypatch, tmp_path):
    use_history(monkeypatch, tmp_path)
    calls = []

    def limit(url, size):
        calls.append(url)
        raise HTTPError(url, 429, "busy", None, None)

    monkeypatch.setattr(prices, "download", limit)
    assert prices.exchange_close("AAPL", DAY) == 332.63
    assert prices.exchange_close("OTHER", DAY) is None
    with pytest.raises(HTTPError):
        prices.exchange_close("OTHER", DAY, report_throttle=True)
    assert len(calls) == 3 and all("historical" in url for url in calls)


def test_daily_close_requires_the_correct_symbol_and_actual_session_time(
    monkeypatch, tmp_path
):
    use_history(monkeypatch, tmp_path)
    info = {
        "lastSalePrice": "$1,041.50",
        "lastTradeTimestamp": "Closed at Dec 24, 2026 1:00 PM ET",
    }
    assert prices._official_close(info, "2026-12-24") == 1041.50
    for wrong in ("4:00 PM ET", "1:00 PM PT", "1:00 PM ET after hours"):
        other = {**info, "lastTradeTimestamp": "Closed at Dec 24, 2026 " + wrong}
        assert prices._official_close(other, "2026-12-24") is None
    assert prices._official_close(info, "2026-12-25") is None

    def get(url, limit):
        if "historical" in url:
            return response(rows=[])
        return json.dumps({"data": {"symbol": "ABCD", "secondaryData": info}}).encode()

    monkeypatch.setattr(prices, "download", get)
    assert prices.exchange_close("XYZ", "2026-12-24") is None
    assert prices.exchange_close("ABCD", "2026-12-24") == 1041.50
    assert prices.exchange_close("../ABCD", "2026-12-24") is None


@pytest.mark.parametrize(
    "issue", ["edit", "future", "preclose", "reassigned", "wrong_day"]
)
def test_revalidate_saved_bar_metadata(monkeypatch, tmp_path, issue):
    dest = use_history(monkeypatch, tmp_path)
    monkeypatch.setattr(prices, "download", lambda *a: response())
    assert prices.exchange_close("AAPL", DAY) == 332.67
    cache = json.loads(dest.read_text())
    cache["row"]["close"] = "$332.70"
    if issue != "edit":
        del cache["record_sha256"]
        if issue == "future":
            cache["observed"] = "2099-12-14T21:01:00+00:00"
        if issue == "preclose":
            cache["observed"] = "2026-12-14T20:59:59+00:00"
        if issue == "reassigned":
            cache["symbol"] = "OTHER"
        if issue == "wrong_day":
            cache["row"]["date"] = "12/11/2026"
        cache["record_sha256"] = prices._capture_hash(cache)
    dest.write_text(json.dumps(cache))
    assert prices.exchange_close("AAPL", DAY) == 332.67
    assert json.loads(dest.read_text())["row"] == ROW


def test_holidays_and_unclosed_sessions_never_request_or_cache_a_price(
    monkeypatch, tmp_path
):
    use_history(monkeypatch, tmp_path)
    monkeypatch.setattr(
        prices, "download", lambda *a: pytest.fail("no network expected")
    )
    assert prices.exchange_close("AAPL", "2026-12-25") is None
    assert prices.exchange_close("AAPL", "2026-12-28") is None
