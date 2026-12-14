"""Check the screen's public ticker lists against the paper strategy inputs."""

from copy import deepcopy
import gzip
import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import scan_archive
from app.forward_research import MODES
from app.trader_lab import EXPERIMENTS


def test_export_is_an_ordered_ticker_only_copy():
    targets = {mode: [] for mode in MODES}
    targets["VALUE"] = [
        {"ticker": "ZZZ", "stop": 12.5, "shares": 17},
        {"ticker": "AAA", "stop": 45.0, "shares": 31},
    ]
    targets["GARP"] = [targets["VALUE"][0]]
    original = deepcopy(targets)
    exported = scan_archive.strategy_candidates("2026-12-11", "BEAR", targets)
    expected = {mode: [] for mode in MODES}
    expected.update(VALUE=["ZZZ", "AAA"], GARP=["ZZZ"])
    assert json.loads(json.dumps(exported, allow_nan=False)) == {
        "day": "2026-12-11",
        "side": "BEAR",
        "by_mode": expected,
    }
    exported["by_mode"]["VALUE"].clear()
    assert targets == original


@pytest.mark.parametrize(
    "side, intraday, expected",
    [
        ("BULL", False, ["AAA", "ZZZ"]),
        ("BEAR", False, ["ZZZ"]),
        ("BEAR", True, ["ZZZ"]),
    ],
)
def test_publication_preserves_regime_and_replay_targets(
    tmp_path, monkeypatch, side, intraday, expected
):
    monkeypatch.setattr(scan_archive, "exchange_close", lambda *args: None)
    monkeypatch.setattr(scan_archive, "saved_source", lambda *args: {})
    day = "2026-12-11"
    captured = "2026-12-14T15:00:00Z" if intraday else "2026-12-11T22:00:00Z"
    stocks = {}
    for ticker, score, defensive, volume in [
        ("ZZZ", 80, True, 2_000_000),
        ("AAA", 85, False, 2_000_000),
        ("HELD", 95, True, 0),
    ]:
        stocks[ticker] = dict(
            row=dict(
                ticker=ticker,
                gate="PASS",
                sector="Industrials",
                st2=False,
                defensive_ok=defensive,
                dollar_volume=volume,
                total_score=score,
                action="HOLD_MONITOR",
                research_action="STRONG_BUY",
                quad="RESEARCH_ONLY",
            ),
            returns={},
        )
    audit = dict(
        decisions={t: {"status": "QUALIFIED"} for t in stocks},
        deep_attempted=len(stocks),
        session_confirmed=True,
        ranking_ready=True,
        entry_ready=False,
        intraday={"day": "2026-12-14"} if intraday else None,
    )
    scan = dict(
        as_of_date=day,
        started_at=captured,
        completed_at=captured,
        full_market_audit=audit,
        regime=dict(market_side=side, regime_verified=True, new_entries_allowed=False),
    )
    ports, _ = scan_archive.publish_observations(tmp_path, scan, stocks, {}, {}, {})
    exported = audit["strategy_candidates"]
    assert exported["day"] == day
    assert exported["side"] == side
    by_mode = exported["by_mode"]
    assert list(by_mode) == list(MODES)
    assert by_mode["VALUE"] == expected
    assert audit["candidate_counts"] == {m: len(by_mode[m]) for m in MODES}
    assert audit["lab"]["candidates"] == {m: by_mode[m] for m in EXPERIMENTS}
    assert not audit["entry_ready"]
    assert not any(p["trade_ledger"] for p in ports.values())
    frozen = tmp_path / "history" / "observations" / (day + ".json.gz")
    if intraday:
        assert not frozen.exists()
    else:
        with gzip.open(frozen, "rt") as stream:
            obs = json.load(stream)
        assert not obs["allow_entries"]
        assert by_mode == {
            m: [r["ticker"] for r in picks] for m, picks in obs["targets"].items()
        }
        assert obs["targets"]["VALUE"][0]["dollar_volume"] == 2_000_000
