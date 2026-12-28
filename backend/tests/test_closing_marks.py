"""Half-day screen prices can value a holding, never recreate a historical order."""

from copy import deepcopy
from datetime import datetime
import gzip
import json

import pytest

from app import scan_archive
from app.closing_marks import archive_marks, screen_bar
from app.forward_research import replay
from app.market_input_cache import MarketInputCache
from app.screen_metadata import regular_session
from app.trader_lab import stock_inputs


DAY = "2026-12-24"
ARCHIVE = "history/scans/2026-12-25T000539Z.json.gz"
CAPTURE = "2026-12-25T00:15:55Z"
STAMP = datetime.fromisoformat("2026-12-24T18:00:02Z")
ROW = dict(
    status="QUALIFIED", price=105, prev_close=100, open=90, low=80, high=110,
    currency="USD", quote_time=STAMP.timestamp(),
)


def test_half_day_close_controls_quotes_cache_and_spread(tmp_path):
    last = datetime.fromisoformat("2026-12-24T17:59:59Z")
    assert regular_session(last)
    assert not regular_session(STAMP)
    assert not regular_session(datetime.fromisoformat("2026-12-25T17:59:59Z"))
    assert MarketInputCache(tmp_path, last).root.name.endswith("before-close")
    assert MarketInputCache(tmp_path, STAMP).root.name.endswith("after-close")
    for stamp, expected in [(last.timestamp(), True), (STAMP.timestamp(), False)]:
        fields = dict(bid_time=stamp, ask_time=stamp)
        assert stock_inputs([dict(trade_date=DAY)], [], fields)["spread_verified"] is expected
    assert screen_bar(ROW, DAY, STAMP)["close"] == 105
    assert screen_bar(ROW, DAY, last) is None
    assert screen_bar(ROW, DAY, STAMP, held=True) is None
    late = dict(ROW, quote_time=STAMP.timestamp() + 300)
    assert screen_bar(late, DAY, datetime.fromisoformat(CAPTURE)) is None
    assert screen_bar(dict(ROW, prev_close=25), DAY, STAMP)["hold"]
    for changes in (dict(quote_time=last.timestamp()), dict(currency="HKD"), dict(price=0),
                    dict(quote_time=10**22), dict(quote_time=float("nan")), dict(low=95)):
        assert screen_bar({**ROW, **changes}, DAY, STAMP) is None


@pytest.mark.parametrize("day,close", [
    ("2026-12-23", "21:00:00Z"), ("2026-07-10", "20:00:00Z"),
    ("2026-11-27", "18:00:00Z"), ("2026-12-24", "18:00:00Z"),
])
def test_publication_guards_the_exact_exchange_boundary(tmp_path, monkeypatch, day, close):
    monkeypatch.setattr(scan_archive, "exchange_close", lambda *a: None)
    monkeypatch.setattr(scan_archive, "saved_source", lambda *a: {})
    capture = f"{day}T{close}"
    stamp = datetime.fromisoformat(capture).timestamp()
    rows = {s: dict(ROW, quote_time=stamp + offset)
            for s, offset in [("OK", 0), ("EARLY", -1), ("FUTURE", 1), ("HELD", 0)]}
    audit = dict(decisions=rows, deep_attempted=0, session_confirmed=True, quote_holds=["HELD"])
    scan = dict(as_of_date=day, started_at=capture, completed_at=capture, full_market_audit=audit)
    scan_archive.publish_observations(tmp_path, scan, {}, {}, {}, {})
    with gzip.open(tmp_path / "history/observations" / f"{day}.json.gz") as stream:
        published = json.load(stream)
    assert set(published["bars"]) == {"OK"}
    assert published["bars"]["OK"]["close"] == 105
    assert published["allow_entries"] is False


def frozen(tmp_path):
    def obs(day, stamp, bars, ticker):
        return dict(date=day, captured_at=stamp, bars=bars, spy_close=500,
                    targets={"VALUE": [dict(ticker=ticker, sector="Tech", stop=93)]},
                    universe_momentum={"top": []})

    observations = [
        obs("2026-12-22", "2026-12-22T22:00:00Z", {}, "A"),
        obs("2026-12-23", "2026-12-23T22:00:00Z", {"A": dict(open=100, low=99, close=100)}, "A"),
        dict(obs(DAY, CAPTURE, {}, "B"), archive=ARCHIVE, ready=False),
    ]
    audit = dict(archive_url=ARCHIVE, quote_reference_session=DAY,
                 session_confirmed=True, decisions={"A": ROW})
    scan_archive.write_gzip(tmp_path / ARCHIVE, dict(date=DAY, captured_at=CAPTURE, audit=audit))
    return observations


def test_only_original_archive_can_repair_missing_not_blocked_marks(tmp_path):
    obs = frozen(tmp_path)[-1]
    proof = {}
    lookup = archive_marks(tmp_path, proof)
    assert lookup(dict(obs, captured_at="2026-12-25T00:20:55Z"), "A") is None
    assert lookup(dict(obs, archive="history/scans/../other.json.gz"), "A") is None
    assert lookup(dict(obs, bars={"A": dict(hold=True)}), "A") is None
    assert proof == {}
    assert lookup(obs, "A") == 105
    assert proof[DAY]["marks"] == {"A": dict(close=105, quote_time=STAMP.timestamp())}
    with gzip.open(tmp_path / ARCHIVE) as stream:
        original = json.load(stream)
    for change in (dict(quote_holds=["A"]), dict(session_confirmed=False), dict(intraday=True),
                   dict(quote_reference_session="2026-12-23"), dict(archive_url="unknown")):
        altered = deepcopy(original)
        altered["audit"].update(change)
        scan_archive.write_gzip(tmp_path / ARCHIVE, altered)
        assert archive_marks(tmp_path, {})(obs, "A") is None


def test_overlay_never_changes_original_orders_or_subsequent_sizing(tmp_path):
    history = frozen(tmp_path)
    history[-1]["ready"] = True
    history.append(dict(date="2026-12-28", captured_at="2026-12-28T21:10:00Z",
                        targets={}, bars={t: dict(open=100, low=99, close=100) for t in "AB"}))
    original = deepcopy(history)
    for fee in (10, 20):
        baseline = replay(history, "VALUE", cost_bps=fee)
        fixed = replay(history, "VALUE", cost_bps=fee, marks=archive_marks(tmp_path, {}))
        assert baseline["missing_marks"] == [[DAY, "A"]]
        assert fixed["missing_marks"] == []
        assert fixed["curve_pts"][2][1] > baseline["curve_pts"][2][1]
        assert fixed["trade_ledger"] == baseline["trade_ledger"]
        assert [t["ticker"] for t in fixed["trade_ledger"]] == ["B", "A"]
    assert history == original


def test_repeated_partial_scan_revalues_without_replacing_daily_file(tmp_path, monkeypatch):
    monkeypatch.setattr(scan_archive, "exchange_close", lambda *a: None)
    monkeypatch.setattr(scan_archive, "saved_source", lambda *a: {})
    for obs in frozen(tmp_path):
        path = tmp_path / "history/observations" / (obs["date"] + ".json.gz")
        scan_archive.write_gzip(path, obs)
    frozen_bytes = path.read_bytes()
    latest = "2026-12-28T06:52:23Z"
    audit = dict(decisions={"A": dict(ROW, price=107)}, deep_attempted=0,
                 session_confirmed=True, ranking_ready=False)
    scan = dict(as_of_date=DAY, started_at=latest, completed_at=latest, full_market_audit=audit)
    ports, _ = scan_archive.publish_observations(tmp_path, scan, {}, {}, {}, {})
    port = ports["VALUE"]
    assert port["open_positions"][0]["current_price"] == 105
    assert port["stale_marks"] == port["missing_marks"] == []
    assert audit["valuation_repairs"][DAY]["archive"] == ARCHIVE
    assert len(port["trade_ledger"]) == 1
    assert path.read_bytes() == frozen_bytes


def test_etf_misalignment_accepts_only_confirmed_preopen_releases(tmp_path):
    from app.etf_receipts import aligned_history
    from app.regime_model import etf_forward

    signal = dict(day=DAY, rule="E", close=500, side="BEAR", target=[0.25, 0, 0.75, 0])
    prev = "2026-12-23"
    h = [
        dict(date=prev, version=4, archive="prior", captured_at=prev + "T21:11:00Z",
             regime_verified=True, market_signal=dict(signal, day=prev)),
        dict(date=DAY, version=4, archive=ARCHIVE, captured_at=CAPTURE, regime_verified=True,
             market_signal=signal, etf_factors=dict(previous="2026-12-22")),
    ]
    original = deepcopy(h)
    path = "history/scans/2026-12-25T030000Z.json.gz"
    factors = dict(previous=prev, overnight=[1.01, 1, 1], intraday=[1, 1.05, 1])
    spy = dict(start=prev, end=DAY, factor=1.01)
    assert etf_forward(h)["status"] == "DATA_HOLD"

    def recover(captured="2026-12-25T03:04:15Z", **updates):
        audit = dict(archive_url=path, quote_reference_session=DAY, session_confirmed=True,
                     market_signal=signal, confirmed_etf_factors=factors, spy_total=spy)
        audit.update(updates)
        scan_archive.write_gzip(tmp_path / path, dict(date=DAY, captured_at=captured, audit=audit))
        scan = dict(as_of_date=DAY, completed_at=captured, full_market_audit=audit)
        return aligned_history(tmp_path, h, scan)

    assert recover(captured="2026-12-28T14:30:00Z") == h
    assert recover(session_confirmed=False) == h
    assert recover(spy_total=dict(spy, factor=1.04)) == h
    assert recover(market_signal=dict(signal, target=[1, 0, 0, 0])) == h
    assert recover(confirmed_etf_factors=dict(factors, overnight=[1.01, 1, 0])) == h
    fixed = recover()
    assert etf_forward(fixed)["status"] == "TRACKING"
    assert fixed[-1] == dict(original[-1], etf_factors=factors, spy_total=spy)
    subsequent = dict(as_of_date="2026-12-28", full_market_audit={})
    assert aligned_history(tmp_path, h, subsequent) == fixed
    assert h == original
