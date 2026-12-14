"""Offline controls for the exploratory P10 list and its forward paper journal."""

import gzip
import math
import sqlite3
from datetime import datetime, timedelta

import pytest
from app import p10_tracking as paper
from app.p10 import CAP_LIMIT, assess, bull_state, rank, rate, targets
from app.p10_lookup import location, matches_signal, read_lookup
from app.p10_market import acquire, filing_quarters, parse_master, reporting, universe


def test_explanation_uses_the_first_failed_condition():
    prices = [10.0] * 20
    rates = [0.003] * 252
    assert assess(prices, rates)["momentum"] == rate(prices, rates)
    assert assess(prices, rates)["ex_best"] == pytest.approx(1.003**125 - 1)
    assert assess(prices[:-1] + [4.99], rates)["reason"] == "PRICE"
    assert assess([math.nan] * 3 + prices[3:], rates)["reason"] == "TRADING"
    assert assess(prices, rates[:-1])["reason"] == "HISTORY"
    for reason, changes in (
        ("MOMENTUM", [-0.001] * 252),
        ("ONE_DAY", [0.0] * 251 + [0.4]),
        ("TREND", [0.0] * 82 + [-0.60] + [0.0] * 43 + [0.001] * 126),
        ("HIGH", rates[:-1] + [-0.17]),
    ):
        assert rate(prices, changes) is None
        assert assess(prices, changes)["reason"] == reason


def test_no_one_day_winner_bad_data_or_lookahead():
    prices = [5.0] * 20
    change = [0.001] * 252
    assert rate(prices, change) == pytest.approx(1.001**126 - 1)
    assert rate(prices, [0.0] * 251 + [2.0]) is None
    assert rate(prices, [0.001] * 251 + [float("nan")]) is None
    assert rate(prices[:-1] + [4.999], change) is None
    assert rate(prices, [float("nan")] * 12 + change[12:]) is not None
    assert rate(prices, [float("nan")] * 13 + change[13:]) is None
    assert rate(prices, [0.005] * 250 + [-0.16, 0.001]) is None
    assert rate(prices, [0.001] * 251) is None
    assert rate([0.0] * 3 + prices[3:], change) is None


def test_deduplication_fixed_ties_and_buffer():
    assert rank(
        [("Z", 1, 0.75), ("A", 1, 0.75), ("B", 2, 0.45), ("C", 3, float("inf"))]
    ) == ["A", "B"]
    names = [f"T{i}" for i in range(25)]
    a = targets(True, names, names[17:24], True)
    assert list(a) == names[17:20] + names[:7] and sum(a.values()) == pytest.approx(1.0)
    assert targets(False, names, (), True) == {"SPY": 0.25}
    assert targets(True, ["AB"], (), False) == {"AB": 0.1}
    assert targets(True, [], (), False) == {}
    with pytest.raises(ValueError):
        targets(None, [], (), False)
    with pytest.raises(ValueError):
        targets(True, ["A", "A"], (), True)


def test_market_state_hysteresis_and_unknown():
    assert bull_state([100.0] * 200) is None
    assert bull_state([100.0] * 198 + [120.0, 100.0]) is None
    assert bull_state([100.0] * 199 + [102.0, 100.0]) is True
    assert bull_state([100.0] * 199 + [98.0, 100.0]) is False
    assert bull_state([100.0] * 199 + [102.0, math.nan]) is None
    assert bull_state([100.0] * 200, False) is False
    assert bull_state([100.0] * 200, True) is True


def test_calendar_early_close_holiday_and_leap_day():
    close, next_day, opening = paper.when("2024-03-28")
    assert next_day == "2024-04-01" and opening > close
    assert paper.when("2026-11-27")[0].hour == 18
    assert paper.when("2024-02-29")[1] == "2024-03-01"
    assert paper.when("2026-12-31")[1] == "2027-01-04"


def test_only_previous_month_interest():
    assert paper.rates_by_month(
        {"2026-11-30": 3.1, "2026-12-01": 7.0, "2027-01-02": 8.0},
        ["2026-12-01", "2026-12-02"],
    ) == {"2026-12": 3.1}
    assert paper.rates_by_month({"2026-11-01": 2.0}, ["2026-12-01"]) == {}


def test_quarterly_index_limits_future_and_reuses_cache(tmp_path):
    raw = gzip.compress(
        b"1|Alpha|10-K|2026-11-10|a\n2|Beta|20-F|2026-11-10|a\n3|Gamma|10-Q|2026-12-11|b\n4|Omega|10-Q|2026-12-12|a\n5|Short|10-Q|2025-01-01|c\n"
    )
    assert len(parse_master(raw)) == 5
    issuers, records = reporting("2026-12-11", tmp_path, lambda u, n: raw)
    assert issuers == {"1": "2026-11-10"} and len(records) >= 2
    assert reporting(
        "2026-12-11", tmp_path, lambda *a: pytest.fail("cache missed")
    ) == (issuers, records)


def listing(cap=100.0, price=10.0, day="2026-12-11", name="Alpha common stock"):
    return {
        "status": "NO_SIGNAL",
        "in_directory": True,
        "listing": {"name": name, "listing_symbol": "AB"},
        "price": price,
        "market_cap": cap,
        "currency": "USD",
        "quote_time": datetime.fromisoformat(day + "T21:00:01+00:00").timestamp(),
    }


def test_pool_before_primary_filters_and_no_old_quote():
    items = {
        "AB": listing(),
        "ZZ": listing(200),
        "US": listing(500, name="Units"),
        "USW": listing(501, name="EPS Warrants"),
        "OLD": listing(300, day="2026-12-10"),
        "NOCAP": listing(None),
        "GAP": listing(1000),
    }
    a = {"decisions": items, "quote_reference_session": "2026-12-11"}
    members, metrics = universe(
        a, {k: 1 for k in items if k != "GAP"}, {"1": "2026-11-10"}
    )
    assert [v[0] for v in members] == ["ZZ", "AB"]
    assert metrics["inspected"] == len(items) and metrics["missing_ids"] == 1
    assert metrics["excluded"] == ["NOCAP", "OLD"]


def test_first_throttle_or_quote_hold_never_retried(tmp_path):
    days = paper.dates_through("2026-12-11")
    calls = []

    def bad(t, d):
        calls.append(t)
        raise ValueError("429 rate limit")

    with sqlite3.connect(":memory:") as conn:
        rows, stats = acquire(
            conn,
            ["OLD", "AB", "BB"],
            days,
            {"quote_holds": {"OLD": True}},
            tmp_path,
            bad,
        )
    assert not rows and calls == ["AB"] and stats["limited"] and stats["deferred"] == 1


def test_split_adjusted_momentum_and_close_conflict():
    dates = paper.dates_through("2026-12-11")
    bars = {d: [10.0, 8.0 * 1.001**i] for i, d in enumerate(dates)}
    other = dict(bars)
    other[dates[-1]] = [19.0, 19.0]
    split = {
        d: [v[0] * (2 if i < 440 else 1), v[1]] for i, (d, v) in enumerate(bars.items())
    }
    gap = dict(bars)
    del gap[dates[-12]]
    brief = {d: bars[d] for d in dates[-100:]}
    data = {"A": bars, "B": other, "C": split, "D": gap, "E": brief}
    scope = [(s, str(i), 100.0, 10.0) for i, s in enumerate(data)]
    result, order = paper.screen(dates[-1], dates, scope, data)
    assert order == ["A", "C"]
    assert result["assessed"] == 3 and result["short_history"] == ["E"]
    assert result["missing"] == ["B", "D"] and result["checks"]["B"] == "PRICE_CONFLICT"
    assert result["shortlist"][0]["momentum"] == pytest.approx(1.001**126 - 1)
    assert result["shortlist"][0]["ex_best"] == pytest.approx(1.001**125 - 1)


def signal(day, bull=True, ready=True):
    return {
        "day": day,
        "ready": ready,
        "index": {"bull": bull},
        "shortlist": [{"ticker": "ALPHA"}],
    }


def stamp(day):
    return paper.when(day)[0] + timedelta(minutes=30)


D0 = "2026-12-31"
D1 = "2027-01-04"
D2 = "2027-01-05"
CASH = {"2027-01": 0.0}
SPY = {D0: 100.0, D1: 95.0, D2: 104.5}
INPUTS = {"ALPHA": {D0: [1.0, 1.0], D1: [100.0, 100.0], D2: [110.0, 110.0]}}
CIKS = {"ALPHA": 1}


def advance(book, day, bull=True, ready=True, at=None, bars=INPUTS, ids=CIKS):
    return paper.advance(
        book, signal(day, bull, ready), at or stamp(day), bars, SPY, CASH, ids
    )


def test_no_backdated_or_double_orders_and_fee():
    book = paper.begin()
    assert (
        advance(book, D0, at=paper.when(D0)[0] - timedelta(seconds=1))[1]
        == "BEFORE_CLOSE"
    )
    assert advance(book, D0, at=paper.when(D0)[2])[1] == "WAIT_MONTH_END"
    assert advance(book, D0, ready=False)[1] == "INCOMPLETE_MONTH"
    lock, event = advance(book, D0)
    assert (
        event == "LOCKED" and not lock["positions"] and lock["pending"]["for_day"] == D1
    )
    assert book == paper.begin() and paper.display(lock)["net"] is None
    bought, event = advance(lock, D1)
    assert (
        event == "FILLED"
        and bought["fills"] == 1
        and bought["fees"] == pytest.approx(0.1 * 0.0025 / (1 + 0.1 * 0.0025))
    )
    assert paper.money(bought) == pytest.approx(1 / (1 + 0.1 * 0.0025))
    assert advance(bought, D1) == (bought, "ALREADY_OBSERVED")
    marked, event = advance(bought, D2)
    assert event == "MARKED" and paper.money(marked) == pytest.approx(
        1.01 / (1 + 0.1 * 0.0025)
    )
    assert marked["spy"] == pytest.approx(1.045)
    assert advance(bought, D2, ids={"ALPHA": 2}) == (bought, "ISSUER_CHANGED")
    assert advance(bought, D2, bars={}) == (bought, "MARK_MISSING")


def test_missing_close_can_repair_but_never_fill_afterwards():
    lock, _ = advance(paper.begin(), D0)
    assert advance(lock, D1, bars={}) == (lock, "FILL_MISSING")
    missed, status = advance(lock, D2)
    assert (
        status == "MISSED_CLOSE" and missed["skipped"] == 1 and not missed["positions"]
    )
    assert advance(missed, D1) == (missed, "ALREADY_OBSERVED")


def test_defensive_sleeve_is_25_percent_and_fee_is_both_ways():
    lock, _ = advance(paper.begin(), D0, bull=False)
    filled, _ = advance(lock, D1, bull=False)
    assert filled["positions"] == {"SPY": pytest.approx(0.25 / (1 + 0.25 * 0.0025))}
    assert paper.display(filled)["exposure"] == 0.25
    old = filled["positions"]["SPY"]
    fees = paper.apply_weights(filled, {"ALPHA": 0.1})
    assert fees == pytest.approx(0.0025 * (old + filled["positions"]["ALPHA"]))
    with pytest.raises(ValueError):
        paper.apply_weights(filled, {"A": 1.1})


def test_fresh_issuer_index_required_and_preview_expires(tmp_path):
    from app.p10_market import issuer_inputs, write_cache

    ref = tmp_path / "ref.gz"
    write_cache(
        ref,
        {
            "day": "2026-12-11",
            "issuers": {"AB": "1"},
            "dates": {"1": "2026-11-01"},
            "sha256": "123",
        },
    )
    ciks, dates, records = issuer_inputs(D0, {}, {}, [], ref)
    assert ciks == {"AB": "1"} and dates == {"1": "2026-11-01"}
    assert not records[-1]["current"] and records[-1]["reference"] == "2026-12-11"
    for day in ("2026-12-10", "2027-01-15"):
        assert issuer_inputs(day, {}, {}, [], ref)[:2] == ({}, {})
    raw = gzip.compress(b"1|Alpha|10-K|2026-11-10|a\n")
    reporting("2026-12-11", tmp_path, lambda u, n: raw)

    def outage(*a):
        raise OSError()

    issuers, records = reporting("2026-12-14", tmp_path, outage)
    assert issuers and not records[0]["current"] and records[1]["current"]


def test_pending_needs_adjusted_close_and_preopen_observation():
    lock, _ = advance(paper.begin(), D0)
    assert advance(lock, D1, bars={"ALPHA": {D1: [100.0, None]}}) == (
        lock,
        "FILL_MISSING",
    )
    late = paper.when(D1)[2] + timedelta(minutes=1)
    missed, event = advance(lock, D1, at=late)
    assert event == "MISSED_CLOSE" and missed["fills"] == 0 and missed["skipped"] == 1


def test_scope_changes_distinguish_membership_issuer_and_screen_decisions():
    original = {
        "CW": [500, "1", "FILTERED"],
        "KEEP": [99, "2", "ELIGIBLE"],
        "REPLACED": [100, "3", "FILTERED"],
        "RERATED": [110, "4", "ELIGIBLE"],
    }
    after = {
        "JBS": [70, "5", "FILTERED"],
        "KEEP": [100, "2", "ELIGIBLE"],
        "REPLACED": [101, "6", "FILTERED"],
        "RERATED": [111, "4", "FILTERED"],
    }
    dropped, added, switched, rerated = paper.scope_changes(original, after)
    assert dropped["ticker"] == "CW" and dropped["cap_after"] is None
    assert added["ticker"] == "JBS" and added["cap_before"] is None
    assert added["cap_after"] == 70 and not added["issuer_changed"]
    assert switched["ticker"] == "REPLACED" and switched["issuer_changed"]
    assert not rerated["issuer_changed"]
    assert rerated["status_before"] == "ELIGIBLE"
    assert rerated["status_after"] == "FILTERED"
    assert paper.scope_changes({}, {}) == []


def test_end_to_end_full_directory_retry_and_fill(tmp_path, monkeypatch):
    syms = {f"S{i:03d}": i for i in range(1, CAP_LIMIT + 4)}

    def snapshot(day):
        audit = {
            "quote_reference_session": day,
            "session_confirmed": True,
            "total_exchange_equities": len(syms),
            "spy_prices": SPY,
            "p10_rates": CASH,
            "decisions": {t: listing(cap=1000 - i, day=day) for t, i in syms.items()},
        }
        return {"as_of_date": day, "full_market_audit": audit, "ingestion": {}}

    calls = []

    def fetch(_db, needed, days, ingest, cache):
        calls.append(set(needed))
        bars = {d: [10.0, 10.0 * 1.001**i] for i, d in enumerate(days)}
        return {
            t: ({k: [v[1], v[1]] for k, v in bars.items()} if t == "^GSPC" else bars)
            for t in needed
            if t not in ingest
        }, {"limited": False}

    def registry(day, cache):
        return {str(i): "2026-11-13" for i in syms.values()}, [
            {
                "quarter": f"{yr}Q{q}",
                "sha256": "c" * 64,
                "current": True,
                "checked": day,
            }
            for yr, q, _ in filing_quarters(day)
        ]

    monkeypatch.setattr(paper, "reporting", registry)
    monkeypatch.setattr(paper, "acquire", fetch)

    def run(scan):
        return paper.publish(
            tmp_path,
            None,
            scan,
            syms,
            clock=lambda: stamp(scan["as_of_date"]),
            cache=tmp_path / "cache",
        )

    entry = snapshot(D0)
    entry["ingestion"]["S420"] = True
    bad = run(entry)
    assert bad["event"] == "INCOMPLETE_MONTH" and not bad["ready"]
    assert read_lookup(tmp_path, bad) is None and not location(tmp_path, D0).exists()
    assert bad["missing"] == ["S420"] and bad["forward"]["first"] is None
    entry["ingestion"].clear()
    entry["full_market_audit"]["decisions"]["S300"]["quote_time"] -= 100
    assert "STALE" in run(entry)["issues"]
    clean = run(snapshot(D0))
    assert (
        clean["ready"] and clean["event"] == "LOCKED" and clean["forward"]["due"] == D1
    )
    assert clean["qualified"] == CAP_LIMIT and clean["coverage"]["inspected"] == len(
        syms
    )
    file = tmp_path / "history" / "p10" / (D0 + ".json.gz")
    view = read_lookup(tmp_path, clean)
    assert view["stocks"]["S001"]["rank"] == 1
    assert view["stocks"]["S500"]["rank"] == 500
    assert view["outside"]["SIZE"] == ["S501", "S502", "S503"]
    assert not matches_signal(view, dict(clean, observed="later"))
    assert not matches_signal(view, dict(clean, ready=False))
    assert not matches_signal(view, dict(clean, shortlist=[]))
    assert not matches_signal(
        dict(view, outside={"SIZE": ["S001", "S501", "S502"]}), clean
    )
    assert not matches_signal(dict(view, stocks={"S001": None}), clean)
    lookup_bytes = location(tmp_path, D0).read_bytes()
    initial = file.read_bytes()
    saved = run(snapshot(D0))["recheck"]
    assert saved["match"] and saved["decisions_match"] and saved["ranking_match"]
    assert saved["scope_changes"] == []
    short = snapshot(D0)
    short["ingestion"]["S420"] = True
    review = run(short)["recheck"]
    assert "COVERAGE" in review["issues"]
    assert review["scope_changes"] is None and review["ranking_match"] is None
    edited = snapshot(D0)
    edited["full_market_audit"]["decisions"]["S080"]["market_cap"] += 0.1
    repeated = run(edited)["recheck"]
    assert (
        not repeated["match"]
        and repeated["decisions_match"]
        and repeated["ranking_match"]
        and repeated["index_match"]
    )
    monkeypatch.setattr(paper, "reporting", lambda day, cache: ({}, []))
    certified = paper.publish(tmp_path, None, snapshot(D0), {}, clock=lambda: stamp(D0))
    assert certified["recheck"]["issuer_session"] == D0
    assert certified["recheck"]["match"] and certified["recheck"]["issues"] == []
    assert certified["recheck"]["rank_changes"] == []
    monkeypatch.setattr(paper, "reporting", registry)
    again = snapshot(D0)
    again["full_market_audit"]["decisions"]["S503"]["market_cap"] = 10000.0
    changed = run(again)
    assert "S503" in calls[-1] and "S503" not in calls[-2]
    assert (
        not changed["recheck"]["match"] and changed["shortlist"] == clean["shortlist"]
    )
    assert (
        not changed["recheck"]["decisions_match"]
        and not changed["recheck"]["ranking_match"]
    )
    assert changed["recheck"]["rank_changes"] == [
        {"ticker": "S500", "before": 500, "after": None},
        {"ticker": "S503", "before": None, "after": 500},
    ]
    assert [
        (v["ticker"], v["cap_before"], v["cap_after"])
        for v in changed["recheck"]["scope_changes"]
    ] == [("S500", 500, None), ("S503", None, 1)]
    assert initial == file.read_bytes()
    assert location(tmp_path, D0).read_bytes() == lookup_bytes
    assert read_lookup(tmp_path, changed) == view
    fill = snapshot(D1)
    fill["full_market_audit"]["decisions"]["S001"].update(price=25.0, market_cap=1.0)
    assert run(fill)["event"] == "FILL_MISSING" and "S001" in calls[-1]
    filled = run(snapshot(D1))
    assert filled["event"] == "FILLED" and filled["forward"]["fills"] == 1
    assert run(snapshot(D1))["forward"] == filled["forward"]
    marked = run(snapshot(D2))
    assert marked["event"] == "MARKED" and marked["forward"]["fills"] == 1
    assert marked["forward"]["net"] == pytest.approx(1.001 / 1.0025 - 1)
    assert len(list(file.parent.glob("*.json.gz"))) == 3
    with pytest.raises(ValueError, match="Out-of-order"):
        run(snapshot(D0))
