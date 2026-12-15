"""Same-day close reconciliation never converts a discrepancy into a valid signal."""

import copy
import gzip
import hashlib
import json
from datetime import timedelta
from pathlib import Path

import pytest

from app import p10_tracking as tracking
from app import public_sources
from app.p10_market import read_cache, write_cache
from app.pages_snapshot import write_snapshot
from scripts import refresh_p10 as helper

DAY = "2026-12-14"
CLOSE, _, OPEN = tracking.when(DAY)


def data(lag=1):
    return {
        "decisions": {
            "AB": {
                "price": 100.0,
                "currency": "USD",
                "quote_time": CLOSE.timestamp() - lag,
            }
        }
    }


@pytest.mark.parametrize(
    ("lag", "price", "passed"),
    [
        (1, 100.02, True),
        (60, 100.0, True),
        (61, 100.0, False),
        (1, 100.115, False),
        (3600, 100.0, False),
        (10, None, False),
        (10, float("nan"), False),
    ],
)
def test_only_fresh_matching_quotes(lag, price, passed):
    audit = data(lag)
    before = copy.deepcopy(audit)
    checked, held, _ = tracking.verify_closes(
        audit, DAY, ["AB"], {}, lambda t, d: price
    )
    bars = {"AB": {DAY: [100.0, 100.0]}}
    actual = tracking.corroborate(bars, DAY, checked, held)
    assert bool(actual) == passed and before == audit and held == set()


def test_hold_cannot_be_lifted_by_a_single_feed_or_prior_day():
    audit = data(0)
    audit.update(quote_holds=["AB"], provider_prices={"AB": 100.0})
    proofs, held, tries = tracking.verify_closes(
        audit, DAY, ["AB"], {}, lambda t, d: 100.04
    )
    assert tries == 1 and held == {"AB"} and proofs["AB"]["retry"]
    valid = {"AB": {DAY: [100.01, 98.2]}}
    assert tracking.corroborate(valid, DAY, proofs, held)["AB"]["daily_close"] == 100.01
    for bar in [
        {DAY: [99.92, 99.92]},
        {DAY: [100.01, 0]},
        {"2026-12-11": [100.0, 100.0]},
    ]:
        available = {"AB": bar}
        assert not tracking.corroborate(available, DAY, proofs, held)
        assert available == {}
    for params in [
        {"official": {"AB": 101.0}},
        {"provider_prices": {}},
        {"supplements": ["AB"]},
    ]:
        test = dict(audit, **params)
        assert not tracking.verify_closes(
            test, DAY, ["AB"], {}, lambda *_: pytest.fail()
        )[0]
    # Do not re-try with a third vendor when a daily price conflict already exists.
    audit["provider_prices"] = {"AB": 102.0}
    assert not tracking.verify_closes(audit, DAY, ["AB"], {}, lambda t, d: 100.0)[0]


def test_dated_exchange_evidence_does_not_roll_forward(monkeypatch, tmp_path):
    def fail(*_):
        raise OSError("offline")

    monkeypatch.setattr(public_sources, "download", fail)
    source = Path(public_sources.__file__).parent / "reference"
    local = tmp_path / "reference"
    local.mkdir()
    monkeypatch.setattr(public_sources, "__file__", str(tmp_path / "public_sources.py"))
    filename = "nasdaq-20261214.json"
    (local / filename).write_bytes((source / filename).read_bytes())
    for sym, value in [("KLAC", 135.3), ("NVDA", 123.55), ("AAPL", 332.63)]:
        assert public_sources.exchange_close(sym, DAY) == value
        assert public_sources.exchange_close(sym, "2026-12-15") is None
    filename = "nasdaq-20261215.json"
    (local / filename).write_bytes((source / filename).read_bytes())
    for sym, value in [("KLAC", 132.66), ("NVDA", 119.13), ("AAPL", 327.63)]:
        assert public_sources.exchange_close(sym, "2026-12-15") == value
        assert public_sources.exchange_close(sym, "2026-12-16") is None


def test_spy_change_disagreement():
    prices = {"2026-12-11": [102.0, 100.0], DAY: [103.0, 101.0]}
    total = {"start": "2026-12-11", "end": DAY, "factor": 1.01}
    assert helper.check_spy(prices, DAY, total)[DAY] == 101.0
    for updates in [{"end": "2026-12-15"}, {"start": "2026-12-10"}, {"factor": 1.02}]:
        with pytest.raises(ValueError):
            helper.check_spy(prices, DAY, dict(total, **updates))


def test_pages_payload_consistency_and_immutable_late_snapshots(tmp_path):
    home = tmp_path
    previous = {"day": DAY, "ready": False, "version": "test"}
    meta = {
        "as_of_date": DAY,
        "full_market_audit": {"p10": previous, "total_exchange_equities": 1},
    }
    stocks = {"AB": {"row": {"company": "x</script>"}, "bars": [23, 77], "waves": [11]}}
    page = home / "index.html"
    page.write_text("window.__META__ = {};\nwindow.__STOCKS__ = {};\n")
    write_snapshot(home, home, meta, stocks)
    assert "</script>" not in page.read_text()
    bulk = gzip.decompress((home / "jarvis-data.json.gz").read_bytes())
    assert json.loads(bulk) == {"meta": meta, "stocks": stocks}
    chart = read_cache(home / "jarvis-charts.json.gz")
    mixed = read_cache(home / "jarvis-main.json.gz")
    assert (
        mixed["meta"]["chart_version"]
        == chart["version"]
        == hashlib.sha256(bulk).hexdigest()
    )
    assert "bars" not in mixed["stocks"]["AB"]
    assert dict(mixed["stocks"]["AB"], **chart["charts"]["AB"]) == stocks["AB"]
    record = home / "history/p10" / f"{DAY}.json.gz"
    write_cache(record, {"day": DAY, "version": "test", "signal": previous})
    audit = {
        "quote_reference_session": DAY,
        "session_confirmed": True,
        "decisions": {"AB": {}},
        "p10": previous,
    }
    scan = home / "history/scans" / "2026-12-14T210110Z.json.gz"
    write_cache(
        scan,
        {
            "audit": audit,
            "date": DAY,
            "captured_at": (CLOSE + timedelta(minutes=1)).isoformat(),
        },
    )
    now = CLOSE + timedelta(minutes=30)
    assert helper.evidence(home, now)[1] == DAY
    with pytest.raises(ValueError):
        helper.evidence(home, OPEN)
    with pytest.raises(ValueError):
        helper.evidence(home, CLOSE)
    with pytest.raises(ValueError):
        helper.refresh(home, home / "public-cache")
    previous["ready"] = True
    write_cache(record, {"day": DAY, "version": "test", "signal": previous})
    with pytest.raises(ValueError):
        helper.evidence(home, now)


def test_index_reuse_requires_price_index_at_every_completed_session(tmp_path):
    days = tracking.dates_through(DAY)
    bundle = {d: 100.0 for d in days[-200:]}
    bundle[DAY] = 96.0
    bundle[tracking.when(DAY)[1]] = 160.0
    feed = {
        "service_report": {"services": {"Yahoo": {"limited": 1}}},
        "p10_index": bundle,
    }

    def refused(*_):
        pytest.fail("Never issue more requests under a throttle")

    rows, stats = tracking.acquire(None, ["^GSPC", "AB"], days, feed, tmp_path, refused)
    assert stats["limited"] and stats["deferred"] == 1 and stats["macro_index"] == 1
    assert list(rows["^GSPC"]) == days[-200:]
    assert tracking.index_state(days, rows["^GSPC"])["bull"] is False
    for missing in (days[-1], days[-79]):
        sample = {**bundle, missing: float("nan")}
        incomplete = {**feed, "p10_index": sample}
        rows, stats = tracking.acquire(
            None, ["^GSPC"], days, incomplete, tmp_path, refused
        )
        assert not rows and stats["deferred"] == 1


def test_no_repeat_on_exchange_throttle(monkeypatch):
    from urllib.error import HTTPError

    calls = []

    def refuse(url, *_):
        calls.append(url)
        raise HTTPError(url, 429, "Wait", {}, None)

    monkeypatch.setattr(public_sources, "download", refuse)
    audit = data(1)
    audit["decisions"]["ZZ"] = dict(audit["decisions"]["AB"])
    proofs, _, attempts = tracking.verify_closes(
        audit,
        DAY,
        ["AB", "ZZ"],
        {},
        lambda t, d: public_sources.exchange_close(t, d, report_throttle=True),
    )
    assert not proofs and attempts == 1 and len(calls) == 1
