import gzip
import json
from types import SimpleNamespace
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def test_groups_interleave_and_oldest_first():
    from app.market_policy import GROUPS, fair_queue, coverage

    rows = [
        dict(ticker=g + str(i), tag=g, sector="s") for g in GROUPS for i in range(5)
    ]
    queue = list(fair_queue(rows, {GROUPS[0] + "4": 3}))
    assert queue[:3] == [GROUPS[0] + "4", GROUPS[1] + "0", GROUPS[2] + "0"]
    assert len(set(queue)) == 15
    audit = dict(
        discovered_candidates=rows,
        decisions={t: dict(deep_status="SCORED") for t in queue},
    )
    audit["decisions"][queue[0]].update(deep_status="DATA_PENDING", wait_runs=5)
    assert coverage(audit)[GROUPS[0]] == dict(
        count=5, scored=4, fraction=0.8, max_wait=5, companies=5, company_scored=4, company_fraction=0.8, funds_scored=0
    )


def test_frozen_reference_ignores_same_day_and_duplicates(tmp_path):
    from app.market_policy import reference_for_day

    (tmp_path / "scans").mkdir()
    for day, x in [(8, 80), (9, 12), (10, 90)]:
        with gzip.open(tmp_path / "scans" / f"{day:02}.json.gz", "wt") as f:
            json.dump(
                dict(
                    date=f"2026-12-{day:02}",
                    scores={
                        str(i): dict(sector="Energy", ev_ebit=x + i) for i in range(5)
                    },
                ),
                f,
            )
    ref = reference_for_day("2026-12-10", tmp_path)
    assert ref["groups"]["Energy"] == dict(count=5, median=14)


def test_filing_reconciliation_and_ttm_no_lookahead():
    from app.filing_index import supplement_filing, reconcile_dates

    r = SimpleNamespace(
        ticker="NVDA",
        financials_pit=[dict(period_end_date="2026-07-31", period_type="TTM")],
    )
    ref = {
        "reports": [
            ["2026-07-26", "2026-08-26", "10-Q"],
            ["2026-10-25", "2026-12-09", "10-Q"],
        ]
    }
    assert reconcile_dates(r, ref, "2026-12-08") == "2026-07-26"
    assert r.financials_pit[0]["filing_date"] == "2026-08-26"
    supplement_filing(r, "2026-12-08")
    assert len(r.financials_pit) == 1
    supplement_filing(r, "2026-12-09")
    supplement_filing(r, "2026-12-10")
    assert len(r.financials_pit) == 2
    assert r.financials_pit[0]["revenue"] == 361808000000


def test_after_hours_never_substituted():
    from app.public_sources import _official_close, exchange_close

    assert (
        _official_close(
            dict(lastTradeTimestamp="Dec 11, 2026 5:18 PM ET", lastSalePrice="$142.50"),
            "2026-12-11",
        )
        is None
    )
    assert exchange_close("KLAC", "2026-12-11") == 141.97


def test_partial_scan_no_trade_or_automatic_exit():
    from app.forward_research import replay
    from app.value_core import evaluate_value_exits

    assert not evaluate_value_exits({}, {"gate_status": "DATA_PENDING"}, 100, 100000)
    obs = [
        dict(
            date=f"2026-12-0{d}",
            captured_at=f"2026-12-0{d}T22:00:00Z",
            ready=False,
            allow_entries=False,
            bars={"A": dict(open=10, low=9, close=11)},
            targets={"VALUE": [dict(ticker="A", stop=8, sector="X")]},
            scored=["A"],
        )
        for d in (7, 8)
    ]
    assert replay(obs, "VALUE")["trade_ledger"] == []


def test_volatility_earnings_correlation_and_costs():
    from app.research_signals import risk_scale, correlated, trading_cost

    assert risk_scale(0.04, 4, 0.25) == 0.125
    assert correlated(dict(enumerate(range(21))), dict(enumerate(range(21))))
    assert not correlated({}, {})
    assert (
        trading_cost(
            dict(volatility=0.03, dollar_volume=1000000, spread_bps=10), 10000, 10
        )
        > 0.001
    )


def test_memo_and_roles_only_accept_exact_citation():
    from app.ai_analyst import _filing_memo

    quote = "Cash provided by operations grew."
    msg = dict(
        analysis="概覽",
        audit="核對",
        moat="技術",
        countercase="反證",
        valuation="倍數",
        risk="監察",
        citations=[dict(url="a", quote=quote), dict(url="b", quote=quote)],
    )
    body, matched = _filing_memo(json.dumps(msg), [dict(url="a", excerpt=quote)])
    assert len(matched) == 1 and all(msg[k] in body for k in msg if k != "citations")


def test_full_cohort_and_adjusted_spy():
    from app.benchmarks import market_momentum, compare, total_return_pair
    import pandas as pd

    cohort = market_momentum([dict(ticker=str(t), chg_52w_pct=t) for t in range(10)])
    assert cohort["top"] == ["9"]
    frame = pd.DataFrame(
        {"Adj Close": [100, 101]}, index=pd.to_datetime(["2026-12-10", "2026-12-11"])
    )
    history = [
        dict(
            date="2026-12-10",
            captured_at="2026-12-10T22:00:00Z",
            universe_momentum=cohort,
        ),
        dict(
            date="2026-12-11",
            spy_total=total_return_pair(frame),
            bars={"9": {"open": 100, "close": 110}},
        ),
    ]
    result = compare(history)
    assert (
        result["spy_total_return_pct"] == 1 and 9 < result["universe_momentum_pct"] < 10
    )
    history[-1]["bars"]["9"]["hold"] = True
    assert compare(history)["universe_momentum_pct"] is None


def test_verified_split_and_dividend_replay():
    from app.forward_research import replay

    history = [
        dict(
            date=f"2026-12-0{d}",
            captured_at=f"2026-12-0{d}T22:00:00Z",
            ready=True,
            allow_entries=True,
            bars={"A": dict(open=100, low=99, close=100)},
            targets={"VALUE": [dict(ticker="A", stop=90, sector="X")]},
            scored=["A"],
        )
        for d in (7, 8, 9)
    ]
    history[-1]["bars"]["A"] = dict(open=50, low=48, close=50, split=2, dividend=1)
    port = replay(history, "VALUE")
    assert not port["closed_count"]
    assert (
        port["open_positions"][0]["shares_held"]
        == 2 * port["trade_ledger"][0]["shares"]
        == port["dividends_usd"]
    )
    history[-1]["bars"]["A"] = dict(open=50, low=48, close=50)
    port = replay(history, "VALUE")
    assert port["rejected"][-1][-1] == "POSSIBLE_CORPORATE_ACTION"
    assert port["open_positions"][0]["mark_date"] == "2026-12-08"


def test_model_amounts_and_malformed_responses_do_not_reach_readers(monkeypatch):
    from app import ai_analyst as ai

    monkeypatch.setenv("GEMINI_API_KEY", "test-only")

    def memo(text):
        monkeypatch.setattr(ai, "_research_call", lambda *args: (text, "test"))
        return ai.generate_stock_ai_memo(
            {"ticker": "AAPL"},
            {},
            None,
            {},
            {
                "business_overview": "Apple",
                "moat": {"sources": ["生態系統"]},
                "numerical_evidence": {"revenue": 478834000000},
            },
        )

    bad = memo("not-json $4788.34B")
    assert (
        bad["status"] == "INVALID_PROVIDER_RESPONSE"
        and "$4788" not in bad["memo_markdown"]
    )
    live = memo(
        json.dumps(dict(analysis="營收 $4788.34B", audit="現金流穩定", moat={"a": "b"}))
    )
    assert live["status"] == "LIVE_RESPONSE"
    assert (
        "營收 4,788.34" in live["memo_markdown"]
        and "4788.34B" not in live["memo_markdown"]
    )
    assert "財報審核：現金流穩定" in live["memo_markdown"]
