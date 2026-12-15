"""Wyckoff v1 synthetic price paths and publishing boundary tests."""

import math
from datetime import date, timedelta

import pytest
from app.wyckoff import WINDOW, Bar, replay


def path(branch="spring", count=33, offset=0):
    """All inputs are fixed. The trend weakens before SC at index 141 + offset."""
    start = date(2011, 6, 1)
    bars = []

    def add(o, h, l, c, v=100):
        d = start + timedelta(days=len(bars))
        bars.append(Bar(str(d), o, h, l, c, v))

    for _ in range(126 + offset):
        add(116, 117, 115, 116)
    for p in range(115, 100, -1):
        add(p + 0.5, p + 1, p - 1, p)
    first = len(bars)
    steps = {
        0: (101, 102, 97, 100, 210),
        1: (100, 103, 100, 102),
        2: (102, 107, 101, 106),
        3: (106, 106, 103, 104),
        5: (101, 102, 99, 100, 85),
        10: (103, 106, 103, 104),
        16: (99, 100, 96, 99, 125)
        if branch == "spring"
        else (100, 101.5, 100, 101, 80),
        19: (99, 100, 98.5, 99.5, 68),
        23: (105, 110, 104, 109, 153),
        24: (109, 110, 108, 109, 130),
        25: (109, 109, 107, 108, 80),
        28: (109, 112, 108, 111.5, 128),
    }
    if branch == "direct":
        del steps[16], steps[19]
    for t in range(count):
        add(*steps.get(t, (103, 104, 102, 103) if t < 23 else (109, 110, 108, 109)))
    return bars, first


def state(bars):
    stream = list(replay(bars))
    if stream and stream[-1][0] == len(bars) - 1:
        return stream[-1][1]


@pytest.mark.parametrize(
    "branch,signals",
    [
        ("spring", ["SC", "AR", "ST", "SPRING", "TEST", "SOS", "LPS", "MARKUP"]),
        ("quiet", ["SC", "AR", "ST", "HL", "SOS", "LPS", "MARKUP"]),
        ("direct", ["SC", "AR", "ST", "SOS", "LPS", "MARKUP"]),
    ],
)
def test_chain_does_not_need_a_spring_and_never_backdates_ar(branch, signals):
    bars, first = path(branch)
    events = state(bars).events
    assert [x.code for x in events] == signals
    assert (
        events[1].day == bars[first + 3].day
        and events[1].peak_day == bars[first + 2].day
    )
    assert state(bars[: first + 3]).resistance is None
    assert state(bars[: first + 4]).resistance == 107
    assert state(bars[: first + 16]).phase == "B"
    assert state(bars[: first + 24]).phase == "D"
    assert state(bars[: first + 28]).phase == "D"
    assert state(bars[: first + 29]).phase == "E"
    assert all(x.support == 97 for i, x, _ in replay(bars) if i >= first)
    # A later fall must not alter an earlier reading (or its evidence tuple).
    for i, x, _ in replay(bars):
        assert x == state(bars[: i + 1]) == state(bars[i - WINDOW + 1 : i + 1])


def test_no_base_from_volume_alone_or_small_pullback():
    bars, first = path()
    no_sc = list(bars)
    no_sc[first] = no_sc[first]._replace(volume=149)
    assert state(no_sc).phase == "-"
    flat = [b._replace(open=101, high=102, low=100, close=101) for b in bars[:first]]
    assert state(flat + bars[first:]).phase == "-"
    hit = list(bars)
    hit[first + 23] = hit[first + 23]._replace(volume=128)
    assert state(hit[: first + 24]).warning == "WEAK_BREAK"
    assert state(hit).phase == "-"


def test_close_below_floor_and_failed_breakout_are_explicit():
    bars, first = path()
    bars[first + 16] = bars[first + 16]._replace(close=96.5)
    bad = state(bars[: first + 17])
    assert bad.phase == "X" and bad.events[-1].code == "LOST"
    assert state(bars[: first + 22]).phase == "-"
    bars, first = path()
    bars[first + 24] = bars[first + 24]._replace(
        open=108, high=109, low=106, close=106.5
    )
    assert state(bars[: first + 25]).warning == "REENTRY"
    bars[first + 25] = bars[first + 25]._replace(
        open=107, high=108, low=106, close=106.75
    )
    bad = state(bars[: first + 26])
    assert bad.phase == "X" and bad.events[-1].code == "FALSE"
    bars[first + 24] = bars[first + 24]._replace(low=104, close=105)
    assert state(bars[: first + 25]).events[-1].code == "FALSE"


def test_spring_expires_and_weak_tests_do_not_confirm():
    bars, first = path(count=16)
    full, _ = path()
    bars.append(full[first + 16])
    for i in range(17, 28):
        bars.append(Bar(full[first + i].day, 99, 100, 98, 99, 140))
    result = state(bars)
    assert result.phase == "B" and result.events[-1].code == "EXPIRED"


def test_no_invalid_values_or_gaps_can_be_silently_spliced():
    bars, first = path()
    for invalid in [
        None,
        bars[first - 1],
        bars[first]._replace(volume=0),
        bars[first]._replace(high=math.nan),
        bars[first]._replace(low=103),
        bars[first]._replace(close=1),
        bars[first]._replace(high=77, low=30, open=70, close=31),
    ]:
        test = bars.copy()
        test[first] = invalid
        assert state(test) is None
    assert state(bars[-125:]) is None
    assert state(bars[-126:]).phase == "E"


def test_scales_preserve_evidence_and_window_expiry():
    bars, first = path(count=90)
    small = [
        Bar(b.day, b.open / 16, b.high / 16, b.low / 16, b.close / 16, b.volume * 16)
        for b in bars
    ]
    assert [b.phase for i, b, _ in replay(small)] == [
        b.phase for i, b, _ in replay(bars)
    ]
    assert state(bars[: first + 85]).phase == "E"
    assert state(bars[: first + 86]).phase == "-"


def watch_inputs():
    import sqlite3
    from datetime import UTC, datetime

    from app.p10_tracking import dates_through

    day = "2026-12-14"
    now = datetime(2026, 12, 14, 21, 10, tzinfo=UTC)
    days = dates_through(day)[-WINDOW:]
    bars, _ = path(count=24)
    rows = [[d, *b[1:], b.close] for d, b in zip(days, bars[-WINDOW:])]
    conn = sqlite3.connect(":memory:")
    conn.execute(
        "CREATE TABLE daily_market_data (ticker,trade_date,open_price,high_price,low_price,close_price,volume,adj_close)"
    )
    names = ("AAA", "BBB", "CCC", "DDD", "EEE", "ZZZ", "YYY")
    dates = dict.fromkeys(names, day)
    for t in names:
        data = [list(x) for x in rows]
        if t == "CCC":
            data[-2][0] = "2026-12-12"
        if t == "DDD":
            data[-1][5] = 0
        if t == "YYY":
            data[-10][6] *= 0.5
        conn.executemany(
            "INSERT INTO daily_market_data VALUES (?,?,?,?,?,?,?,?)",
            [(t, *row) for row in data],
        )
    stocks = {
        t: {
            "row": {
                "ticker": t,
                "quote_hold": t == "BBB",
                "quote_date": day,
                "price": 108 if t == "EEE" else 109,
            }
        }
        for t in names
    }
    rec = {
        "price": 109,
        "currency": "USD",
        "quote_time": now.timestamp(),
        "priority": 31,
        "stage": "BELOW_LIQUIDITY",
    }
    records = {t: dict(rec) for t in (*names, "NONRANK", "PARTIAL", "SHORT", "STALE")}
    records["STALE"]["quote_time"] -= 86400
    audit = {
        "quote_reference_session": day,
        "session_confirmed": True,
        "decisions": records,
        "strategy_candidates": {"by_mode": {"VALUE": ["BBB", "AAA"]}},
    }
    ingest = {
        "quote_dates": dates,
        "wyckoff_market": {"SPY": rows, "IWM": rows},
        "wyckoff_extra": {"NONRANK": rows, "SHORT": rows[1:], "STALE": rows},
    }
    scan = {"as_of_date": day, "full_market_audit": audit, "ingestion": ingest}
    return conn, scan, stocks, now, rows, days


def test_watch_checks_nonranked_symbols_and_publishes_one_chart_version(tmp_path):
    import gzip
    import hashlib
    import json
    from copy import deepcopy
    from pathlib import Path

    from app.pages_snapshot import write_snapshot
    from app.wyckoff_watch import attach

    conn, scan, stocks, now, _rows, days = watch_inputs()
    audit = scan["full_market_audit"]
    original = deepcopy(audit)
    attach(conn, scan, stocks, now)
    w = audit["wyckoff"]
    assert w["history"]["sos"]["paired"] == 344 and w["history"]["loss"] == 120
    assert w["shortDays"] == ["2026-11-27"]
    assert w["ready"] and w["checked"] == 11 == w["roster"]
    assert w["usable"] == 3 and w["counts"] == {"D": 3}
    assert w["excluded"] == {
        "HOLD": 2,
        "GAP": 1,
        "INVALID": 1,
        "SHORT": 1,
        "ADJUSTMENT": 1,
        "NO_BARS": 1,
        "STALE": 1,
    }
    assert list(w["extra"]) == ["NONRANK"] and w["extra"]["NONRANK"]["close"] == 109
    assert w["missing"] == {"PARTIAL": "NO_BARS", "STALE": "STALE", "SHORT": "SHORT"}
    assert audit["decisions"]["NONRANK"]["wy_state"] == "SOS"
    assert audit["decisions"]["CCC"]["wy_state"] == "GAP"
    assert audit["strategy_candidates"] == original["strategy_candidates"]
    for t, r in audit["decisions"].items():
        assert {k: v for k, v in r.items() if k != "wy_state"} == original["decisions"][
            t
        ]
    x = stocks["AAA"]["wyckoff"]
    assert x["phase"] == "D" and x["s"] == 97 and x["r"] == 107 and x["rel20"] == 0
    assert x["events"][-1][:3] == ["SOS", days[-1], 109]
    assert w["market"]["QQQ"] == {"error": "SHORT"}
    assert w["market"]["SPY"]["bars"] == stocks["AAA"]["wyBars"]
    assert len(stocks["AAA"]["wyBars"]) == len(w["days"]) == 90
    assert "wyBars" not in stocks["BBB"]
    write_snapshot(
        tmp_path,
        Path(__file__).parents[1] / "app" / "static",
        {"full_market_audit": audit},
        stocks,
    )

    def read(k):
        return gzip.decompress((tmp_path / f"jarvis-{k}.json.gz").read_bytes())

    main = json.loads(read("main"))
    chart = json.loads(read("charts"))
    assert (
        main["meta"]["chart_version"]
        == chart["version"]
        == hashlib.sha256(read("data")).hexdigest()
    )
    assert (
        main["stocks"]["AAA"]["wyckoff"] == x and "wyBars" not in main["stocks"]["AAA"]
    )
    assert chart["charts"]["AAA"]["wyBars"] == stocks["AAA"]["wyBars"]
    conn.close()


def test_fail_closed_on_early_stale_recovery_or_partial_quotes():
    from app.wyckoff_watch import attach

    conn, scan, stocks, now, _rows, days = watch_inputs()
    audit = scan["full_market_audit"]
    attach(conn, scan, stocks, now)
    assert audit["wyckoff"]["ready"]
    for patch, observed in [
        ({"quote_recovery": True}, now),
        ({"session_confirmed": False}, now),
        ({"quote_reference_session": days[-2]}, now),
        ({"intraday": {"day": days[-1]}, "close_source": {"day": days[-1]}}, now),
        ({"intraday": {"day": "2026-12-15"}}, now),
        ({}, now.replace(hour=20)),
        ({}, now.replace(tzinfo=None)),
    ]:
        before = audit.copy()
        audit.update(patch)
        attach(conn, scan, stocks, observed)
        assert not audit["wyckoff"]["ready"] and audit["wyckoff"]["reason"] == "SESSION"
        assert "wy_state" not in audit["decisions"]["AAA"]
        assert "wyckoff" not in stocks["AAA"] and "wyBars" not in stocks["AAA"]
        audit.clear()
        audit.update(before)
    audit.update(intraday={"day": "2026-12-15"}, close_source={"day": days[-1]})
    attach(conn, scan, stocks, now + timedelta(hours=20))
    assert audit["wyckoff"]["day"] == days[-1] and audit["wyckoff"]["ready"]
    conn.close()
    attach(conn, scan, stocks, now)
    assert audit["wyckoff"]["reason"] == "DATA" and "wyckoff" not in stocks["AAA"]


def test_adjustment_bounds_corrupt_etf_and_mismatch_do_not_break_other_names():
    from app.wyckoff_watch import attach, candles

    conn, scan, stocks, now, rows, days = watch_inputs()
    both = [list(r) for r in rows]
    both[0] = [days[0], 116, 116, 116, 116, 100, 113.9999]
    for r in both[1:-5]:
        r[-1] *= 0.983
    adjusted, err = candles(both, days)
    assert not err and adjusted[0].valid()
    assert adjusted[0].close == pytest.approx(113.9999)
    assert adjusted[-1].close == rows[-1][4]
    assert adjusted[13].volume == rows[13][5]
    both[0][2] -= 0.000001
    assert candles(both, days)[1] == "INVALID"
    assert candles(rows, days[:-1])[1] == "GAP"
    scan["regime"] = {"spy_close": 99}
    scan["ingestion"]["wyckoff_market"]["QQQ"] = [None] * WINDOW
    scan["ingestion"]["quote_holds"] = {"NONRANK": True}
    attach(conn, scan, stocks, now)
    w = scan["full_market_audit"]["wyckoff"]
    assert w["market"]["SPY"]["error"] == "HOLD"
    assert w["market"]["QQQ"]["error"] == "INVALID"
    assert w["market"]["IWM"]["phase"] == "D" and w["market"]["IWM"]["rel20"] is None
    assert stocks["AAA"]["wyckoff"]["rel20"] is None and not w["extra"]
    conn.close()


def test_market_adapter_uses_existing_yahoo_bars_and_never_a_proxy(monkeypatch):
    import pandas as pd
    from app import market_scanner
    from app.wyckoff_watch import capture

    conn, _scan, _stocks, now, rows, days = watch_inputs()
    frame = pd.DataFrame(
        [r[1:] for r in rows],
        columns=["Open", "High", "Low", "Close", "Volume", "Adj Close"],
        index=pd.to_datetime(days),
    )
    assert capture(frame) == rows
    assert not capture(frame.drop(columns=["Low"]))
    assert not capture(frame.iloc[::-1])
    assert not capture(pd.concat([frame, frame.iloc[-1:]]))
    calls = []

    def mock(*args, **kwargs):
        calls.append(args)
        return pd.concat({"SPY": frame, "IEF": frame, "IWM": frame}, axis=1)

    monkeypatch.setattr(market_scanner.yf, "download", mock)
    monkeypatch.setattr(market_scanner, "_now_utc", lambda: now)
    monkeypatch.setattr(market_scanner, "_REGIME_CACHE", {"data": None, "ts": 0})
    for _ in range(2):
        out = {}
        regime = market_scanner.evaluate_market_regime(
            conn, True, as_of=days[-1], market_bars=out
        )
        assert not out["QQQ"] and out["SPY"] == rows and out["IWM"] == rows
        assert "_wyckoff_market" not in regime
    assert len(calls) == 1
    conn.close()


def enable_recheck(scan):
    service = {"enabled": True, "limited": 0, "used": 12, "cap": None}
    ingest = scan["ingestion"]
    ingest["service_report"] = {"services": {"Yahoo": service}}
    ingest["cached_inputs"] = {t: "cached" for t in ingest["quote_dates"]}
    ingest["sources"] = dict.fromkeys(ingest["quote_dates"], "yfinance")
    return service


def test_recheck_only_bad_cached_panels_and_reuse_without_changing_main_data(
    tmp_path, monkeypatch
):
    from copy import deepcopy

    from app import wyckoff_recheck
    from app.wyckoff_watch import attach

    conn, scan, stocks, now, rows, days = watch_inputs()
    service = enable_recheck(scan)
    audit = scan["full_market_audit"]
    calls = []
    original = deepcopy(stocks)

    def download(t, window):
        calls.append(t)
        assert window == days
        return rows

    monkeypatch.setattr(wyckoff_recheck, "download", download)
    attach(conn, scan, stocks, now, repair_cache=tmp_path)
    assert calls == ["DDD"]
    assert stocks["DDD"]["wyckoff"]["rechecked"] is True
    assert stocks["DDD"]["wyckoff"]["phase"] == "D"
    assert audit["wyckoff"]["rechecks"] == {"requests": 1, "restored": 1}
    assert service["used"] == 13 and service["ok"] == 1
    assert conn.execute(
        "SELECT volume FROM daily_market_data WHERE ticker='DDD' AND trade_date=?",
        (days[-1],),
    ).fetchone() == (0,)
    assert all(stocks[t]["row"] == original[t]["row"] for t in original)
    service["limited"] = 1
    attach(conn, scan, stocks, now, repair_cache=tmp_path)
    assert calls == ["DDD"] and audit["wyckoff"]["rechecks"] == {
        "cached": 1,
        "restored": 1,
    }
    assert service["used"] == 13
    assert stocks["BBB"]["wyckoff"]["error"] == "HOLD"
    assert stocks["YYY"]["wyckoff"]["error"] == "ADJUSTMENT"
    conn.close()


@pytest.mark.parametrize(
    "mode",
    [
        "date",
        "historical",
        "close",
        "range",
        "limit",
        "cap",
        "uncached",
        "interrupt",
        "no_cache",
        "no_budget",
    ],
)
def test_recheck_refuses_conflicts_and_respects_existing_limits(
    mode, tmp_path, monkeypatch
):
    from app import wyckoff_recheck
    from app.wyckoff_watch import attach

    conn, scan, stocks, now, rows, days = watch_inputs()
    service = enable_recheck(scan)
    calls = []
    if mode == "date":
        rows[77][0] = days[78]
    if mode == "historical":
        rows[78][4] *= 1.2
    if mode == "close":
        rows[-1][4] += 0.02
    if mode == "range":
        rows[78][1] = rows[78][2] + 5
    if mode == "limit":
        service["limited"] = 1
    if mode == "cap":
        service["cap"] = service["used"]
    if mode == "no_budget":
        monkeypatch.setattr(wyckoff_recheck, "MAX_PER_CLOSE", 0)
    if mode == "uncached":
        scan["ingestion"]["cached_inputs"].clear()
    if mode == "interrupt":
        conn.execute(
            "UPDATE daily_market_data SET volume=0 WHERE ticker='ZZZ' AND trade_date=?",
            (days[-1],),
        )

    def download(t, _days):
        calls.append(t)
        if mode == "interrupt":
            raise RuntimeError("429")
        return rows

    monkeypatch.setattr(wyckoff_recheck, "download", download)
    attach(
        conn, scan, stocks, now, repair_cache=None if mode == "no_cache" else tmp_path
    )
    assert scan["full_market_audit"]["wyckoff"]["ready"]
    assert stocks["DDD"]["wyckoff"] == {"error": "INVALID"}
    assert stocks["AAA"]["wyckoff"]["phase"] == "D"
    if mode in ("uncached", "limit", "cap", "no_cache", "no_budget"):
        assert not calls
    else:
        assert calls == ["DDD"]
    if mode == "interrupt":
        assert service["limited"] == 1 and "wyBars" not in stocks["ZZZ"]
    conn.close()


def test_incremental_fetch_does_not_carry_a_contradictory_bar_into_next_day():
    from types import SimpleNamespace

    from app.providers.yfinance_provider import price_history

    calls = []
    good = {
        "trade_date": "2026-12-11",
        "open_price": 90,
        "high_price": 101,
        "low_price": 80,
        "close_price": 100,
        "adj_close": 99,
        "volume": 75,
    }
    prior = SimpleNamespace(
        daily_bars=[dict(good, high_price=95, trade_date="2026-12-10"), good]
    )
    ticker = SimpleNamespace(history=lambda **kw: calls.append(kw) or "new panel")
    assert price_history(ticker, prior, "2026-12-14") == ("new panel", False)
    assert calls == [{"period": "5y", "auto_adjust": False}]


def test_dated_reference_never_survives_a_changed_listing_session_or_quote(
    tmp_path, monkeypatch
):
    import gzip
    import json

    from app import wyckoff_reference as ref
    from app.wyckoff_watch import analyse, attach

    conn, scan, stocks, now, rows, days = watch_inputs()
    day = days[-1]
    audit = scan["full_market_audit"]
    rec = audit["decisions"]["PARTIAL"]
    rec.update(
        in_directory=True,
        listing={"name": "Partial Co."},
        prev_close=105,
        open=106,
        low=105,
    )
    result, _ = analyse(rows, days)
    entry = {
        "identity": ref.identity("PARTIAL", rec),
        "observation": result,
        "return20": 2.5,
    }
    saved = {"PARTIAL": entry}
    doc = {
        "day": day,
        "version": ref.VERSION,
        "calendar": ref.digest(days),
        "rows": saved,
        "checksum": ref.digest(saved),
    }
    monkeypatch.setattr(ref, "ROOT", tmp_path)
    path = tmp_path / "wyckoff-20261214.json.gz"
    path.write_bytes(gzip.compress(json.dumps(doc).encode()))
    assert ref.read(days) == saved
    assert not ref.read([*days[:-1], "2026-12-15"])
    assert not ref.read(["2000-01-01", *days[1:]])
    assert ref.match(saved, "PARTIAL", rec, day, 2)["rel20"] == 0.5
    for change in (
        {"listing": {"name": "Different"}},
        {"in_directory": False},
        {"price": 108.99},
        {"quote_time": rec["quote_time"] - 1200},
        {"prev_close": 106},
        {"currency": "CAD"},
        {"open": 106.1},
        {"low": 104},
    ):
        assert ref.match(saved, "PARTIAL", {**rec, **change}, day, 2) is None
    assert ref.match(saved, "PARTIAL", rec, "2026-12-15", 2) is None
    attach(conn, scan, stocks, now)
    board = audit["wyckoff"]
    assert board["daily_references"] == 1 and board["usable"] == 4
    assert (
        board["extra"]["PARTIAL"]["daily_reference"]
        and board["extra"]["PARTIAL"]["name"] == "Partial Co."
    )
    assert board["extra"]["PARTIAL"]["phase"] == "D" and "PARTIAL" not in stocks
    scan["ingestion"]["wyckoff_extra"]["PARTIAL"] = rows[:-1]
    attach(conn, scan, stocks, now)
    assert audit["wyckoff"]["missing"]["PARTIAL"] == "STALE"
    scan["ingestion"]["wyckoff_extra"]["PARTIAL"] = rows
    attach(conn, scan, stocks, now)
    assert "daily_reference" not in audit["wyckoff"]["extra"]["PARTIAL"]
    assert not audit["wyckoff"]["daily_references"]
    doc["rows"]["PARTIAL"]["observation"]["phase"] = "A"
    path.write_bytes(gzip.compress(json.dumps(doc).encode()))
    assert not ref.read(days)
    path.write_bytes(b"invalid")
    assert not ref.read(days)
    conn.close()


def test_published_supplement_is_confined_to_the_original_observation():
    from app.p10_tracking import dates_through
    from app.wyckoff_reference import read

    days = dates_through("2026-12-14")[-126:]
    sample = read(days)
    assert len(sample) == 281
    assert all(x["observation"].get("phase") for x in sample.values())
    assert all("bars" not in x["observation"] for x in sample.values())
    assert all(len(x["identity"]) == 64 for x in sample.values())
    assert sample["AMZN"]["observation"]["events"][-1][1] == "2026-11-06"
    assert sample["MSFT"]["observation"]["phase"] == "-"


def review_path(bars):
    from app.wyckoff_watch import analyse

    window = bars[-WINDOW:]
    rows = [[*b, b.close] for b in window]
    return analyse(rows, [b.day for b in window])[0]


def test_secondary_pending_compares_price_volume_and_spread_without_rounding():
    bars, sc = path(count=6)
    assert "pending" not in review_path(bars[: sc + 4])  # AR confirmed just now
    waiting = review_path(bars[: sc + 5])["pending"]
    assert waiting["target"] == "ST" and waiting["left"] == 31
    assert not waiting["checks"]["zone"] and not waiting["checks"]["window"]
    assert review_path(bars)["phase"] == "B"
    assert "pending" not in review_path(bars)  # ST cannot precede SOS on the same bar
    bars[-1] = bars[-1]._replace(high=104, volume=110.001)
    current = review_path(bars)
    assert current["phase"] == "A" and current["rv"] == 1.10
    p = current["pending"]
    assert p["target"] == "ST" and p["day"] == bars[-1].day
    assert p["low"] == 99 and p["left"] == 30
    assert p["checks"] == {
        "window": True,
        "zone": True,
        "inside": True,
        "volume": True,
        "relative": False,
        "range": False,
    }
    bars[-1] = bars[-1]._replace(high=103.999, volume=110)
    assert review_path(bars)["phase"] == "B"
    bars[-1] = bars[-1]._replace(open=102, low=101.001, close=102)
    assert review_path(bars)["pending"]["checks"]["zone"] is False


def test_pending_spring_and_breakout_follow_actual_event_order():
    bars, sc = path()
    assert "pending" not in review_path(bars[: sc + 17])
    pending = review_path(bars[: sc + 18])["pending"]
    assert pending["target"] == "TEST" and pending["left"] == 9
    assert pending["checks"]["zone"] is False and pending["checks"]["volume"]
    ready = review_path(bars[: sc + 20])
    assert ready["events"][-1][0] == "TEST"
    assert ready["pending"]["target"] == "SOS"
    assert not ready["pending"]["checks"]["level"]
    assert "pending" not in review_path(bars[: sc + 24])
    assert "pending" not in review_path(bars)
    bars[sc + 23] = bars[sc + 23]._replace(volume=129.999)
    pending = review_path(bars[: sc + 24])["pending"]
    assert pending["target"] == "SOS"
    assert [k for k, v in pending["checks"].items() if not v] == ["relative"]
    bars[sc + 23] = bars[sc + 23]._replace(volume=130)
    assert review_path(bars[: sc + 24])["phase"] == "D"


def test_unconfirmed_windows_cannot_be_extended_by_display():
    bars, sc = path(count=37)
    for i in range(sc + 4, len(bars)):
        bars[i] = bars[i]._replace(open=103, high=104, low=102, close=103, volume=100)
    pending = review_path(bars[: sc + 36])["pending"]
    assert pending["target"] == "ST" and pending["left"] == 0
    assert "pending" not in review_path(bars)
    bars, sc = path(count=28)
    for i in range(sc + 17, len(bars)):
        bars[i] = bars[i]._replace(open=103, high=104, low=102, close=103, volume=100)
    pending = review_path(bars[:-1])["pending"]
    assert pending["target"] == "TEST" and pending["left"] == 0
    assert review_path(bars)["pending"]["target"] == "SOS"
