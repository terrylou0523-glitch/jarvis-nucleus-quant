"""No live broker access is required to verify the close-only lab."""

import itertools
from copy import deepcopy
from datetime import date, timedelta
from math import sqrt
from statistics import stdev

import pytest

from app.p10_market import write_cache
from app.reversal import episodes, observe
from app.risk_watch import attach, diagnostic, volatility_cap


def calendar(n):
    first = date(2026, 12, 11) - timedelta(days=n - 1)
    return [(first + timedelta(days=i)).isoformat() for i in range(n)]


def status(v, single=False):
    d = calendar(len(v))
    return observe(dict(zip(d, v)), d, single=single)


def recovery():
    return [100.0] * 270 + [
        90.0,
        87.0,
        86.0,
        85.0,
        85.0,
        86.0,
        87.0,
        88.0,
        89.0,
        90.0,
        91.0,
        92.0,
        93.0,
        94.0,
        95.0,
    ]


def test_confirmation_uses_most_recent_tie_and_locks_the_floor():
    v = recovery()
    events, _ = episodes(v)
    e = events[0]
    assert e.start == 270 and e.low == 274
    i, low = e.marks["confirm"]
    assert low == 274 and i - low >= 3 and v[i] > max(v[i - 10 : i])
    assert v[i] > sum(v[i - 19 : i + 1]) / 20
    assert e.reason == "recovered" and e.end == 284
    assert status(v[:i])["state"] == "watch"
    assert status(v[: i + 1])["state"] == "new"
    assert status(v[: i + 1] + [92.0])["state"] == "seen"
    x = v[: i + 1] + [83.0, 84.0, 84.0, 91.0, 92.0, 93.0, 94.0]
    earlier = episodes(x)[0][0]
    assert earlier.marks["confirm"] == (i, low)
    assert status(x)["state"] == "broken"
    assert status(x)["anchor"] != status(x)["low_day"]
    assert status(x)["breached"] == calendar(len(x))[i + 1]
    assert status(v + [99.0])["state"] == "outside"


def test_every_signal_is_identical_with_and_without_future_bars():
    prices = (
        recovery()
        + [99.0, 90.0, 87.0, 80.0, 78.0, 79.0, 82.0, 89.0, 93.0, 95.0, 98.0] * 4
    )
    full = episodes(prices)[0]
    for k in range(250, len(prices) + 1):
        short = episodes(prices[:k])[0]
        assert [e.start for e in short] == [e.start for e in full if e.start < k]
        for a, b in zip(short, full):
            assert a.marks == {r: x for r, x in b.marks.items() if x[0] < k}


def test_expiry_and_rollover_do_not_repeat_signals_while_still_falling():
    prices = [100.0] * 252 + [90.0 * 0.999**i for i in range(550)]
    events, armed = episodes(prices)
    assert len(events) == 1 and events[0].reason == "expired" and not armed
    assert events[0].end - events[0].start == 251
    assert status(prices)["state"] == "waiting"
    assert len(episodes(prices + [100.0, 90.0])[0]) == 2


def test_incomplete_bad_or_ambiguous_history():
    assert status([100.0] * 251)["state"] == "missing"
    assert status([100.0] * 251 + [90.0])["state"] == "waiting"
    assert status([100.0] * 271 + [90.0])["state"] == "watch"
    assert status([100.0] * 271 + [90.0], True)["state"] == "outside"
    assert status([100.0] * 271 + [80.0], True)["state"] == "watch"
    for bad in (float("nan"), float("inf"), True, None, -1, 0, "95"):
        assert status(recovery() + [bad])["state"] == "missing"
    values = recovery()
    d = calendar(len(values))
    q = dict(zip(d, values))
    q.pop(d[-12])
    assert observe(q, d)["state"] == "missing"
    assert observe(q, d[::-1])["state"] == "missing"
    with pytest.raises(ValueError):
        episodes([100.0, 0.0])


def test_rsi_recovery_and_two_closes_above_average_are_distinct():
    v = [100.0] * 276 + [
        89.0,
        85.0,
        83.0,
        84.0,
        86.0,
        89.0,
        90.0,
        92.0,
        96.0,
        98.0,
        99.0,
        100.0,
    ]
    h = episodes(v)[0][0]
    assert h.marks["rsi"][0] > h.start and h.marks["rsi"][0] <= h.end
    assert "ma50" not in h.marks
    w = [100.0] * 270 + [80.0] * 60 + [82.0, 84.0, 88.0, 93.0]
    a = episodes(w)[0][0]
    assert a.marks["ma50"][0] == 331
    assert a.marks["confirm"][0] == 332


def test_diagnostic_warmup_and_week_or_month_end_only(tmp_path):
    d = calendar(22)
    records = []
    for i, day in enumerate(d):
        b = {
            "day": day,
            "fills": 1,
            "bull": True,
            "positions": {"EX": 1.0 + 0.06 * (i % 2)},
            "cash": 0,
        }
        records.append(b)
        write_cache(
            tmp_path / (day + ".json.gz"), {"day": day, "book": b, "version": "demo"}
        )
    s = {"version": "demo", "day": d[-1], "next_session": "2026-12-14", "ready": True}
    x = diagnostic(tmp_path, d, s, b)
    assert x["sessions"] == 21 and x["review"] and x["multiplier"] == 0.25
    assert "multiplier" not in diagnostic(tmp_path, d, dict(s, ready=False), b)
    assert "multiplier" not in diagnostic(tmp_path, d, s, dict(b, bull=False))
    assert "multiplier" not in diagnostic(
        tmp_path, d, s, dict(b, pending={"bull": False})
    )
    next_day = dict(s, day=d[-2], next_session=d[-1])
    assert diagnostic(tmp_path, d[:-1], next_day, records[-2])["review"] is False
    (tmp_path / (d[9] + ".json.gz")).unlink()
    limited = diagnostic(tmp_path, d, s, b)
    assert limited["sessions"] == 11 and "sigma" not in limited
    assert volatility_cap([1.0] * 21) is None
    assert volatility_cap([1.0] * 22)["multiplier"] == 1
    assert volatility_cap([1.0] * 21 + [float("nan")]) is None
    nav = [1.0 + 0.02 * (i % 2) for i in range(22)]
    sigma = stdev([b / a - 1 for a, b in itertools.pairwise(nav)]) * sqrt(252)
    assert abs(volatility_cap(nav)["multiplier"] - 0.2 / sigma) < 1e-7


def test_optional_diagnostic_is_isolated_from_paper_positions_and_trade_gates(tmp_path):
    v = recovery()
    i = episodes(v)[0][0].marks["confirm"][0]
    d = calendar(i + 1)
    check = {s: "FILTERED" for s in ["AAA", "BBB", "CCC"]}
    check["CCC"] = "PRICE_CONFLICT"
    rows = {
        k: {day: [p, (p if p == 100 else p * 0.8)] for day, p in zip(d, v)}
        for k in ["^GSPC", "AAA", "CCC"]
    }
    s = {
        "version": "demo",
        "day": d[-1],
        "issues": [],
        "next_session": "2026-12-14",
        "ready": False,
    }
    b = {"positions": {}, "fills": 0, "cash": 1.0}
    context = {
        "quote_reference_session": d[-1],
        "session_confirmed": True,
        "entry_ready": False,
        "spy_prices": dict(zip(d, v)),
        "p10": s,
    }
    args = [tmp_path, d, s, b, rows, check]
    original = deepcopy(args)
    audit = deepcopy(context)
    attach(audit, *args)
    screen = audit.pop("risk_watch")
    assert screen["index"]["state"] == screen["spy"]["state"] == "new"
    assert screen["shadow"]["sessions"] == 0
    assert screen["checked"] == 3 and screen["usable"] == 1
    assert set(screen["stocks"]) == {"AAA"}
    assert args == original and audit == context
    for change in [
        {"session_confirmed": False},
        {"quote_reference_session": d[-2]},
        {"quote_recovery": True},
        {"intraday": True},
    ]:
        skipped = dict(audit, risk_watch=screen, **change)
        attach(skipped, *args)
        assert "risk_watch" not in skipped
    attach(audit, tmp_path, d, dict(s, issues=["PREVIEW_ONLY"]), b, rows, check)
    assert not audit.get("risk_watch")
    attach(audit, tmp_path, d, s, b, None, check)
    assert not audit.get("risk_watch")


def test_market_batch_does_not_validate_equities_or_override_complete_close():
    from app.p10_tracking import dates_through, when
    from app.risk_watch import market_fallback

    day = "2026-12-14"
    days = dates_through(day)
    close = when(day)[0]
    v = recovery()
    i = episodes(v)[0][0].marks["confirm"][0]
    series = dict(zip(days[-(i + 1) :], v[: i + 1]))
    audit = {
        "quote_reference_session": day,
        "quote_recovery": {"day": day},
        "session_confirmed": True,
    }
    ingestion = {"p10_index": series}
    market_fallback(audit, ingestion, day, close - timedelta(seconds=1))
    assert "risk_watch" not in audit
    market_fallback(audit, {}, day, close)
    assert "risk_watch" not in audit
    market_fallback(audit, ingestion, day, close)
    r = audit["risk_watch"]
    assert r["macro_only"] and r["index"]["state"] == "new"
    assert r["spy"]["state"] == "missing" and not r["stocks"] and "shadow" not in r
    audit["risk_watch"] = {"version": "original"}
    market_fallback(audit, ingestion, day, close)
    assert audit["risk_watch"] == {"version": "original"}
