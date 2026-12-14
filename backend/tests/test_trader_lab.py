import json
import sys
from pathlib import Path

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).parents[1]))
from app.forward_research import replay, ranked_candidates
from app.trader_lab import (
    estimate_costs,
    event_windows,
    trend_signal,
    revision,
    enrich_lab,
)
from app.session_quotes import screen_queue, repair_order, chart_fields
from app.ai_analyst import _filing_memo
from app.filing_signals import issuer_note
from app.research_signals import trading_cost, correlated


def test_screen_rotation_does_not_lose_listings(tmp_path):
    x = dict(
        A=dict(status="STALE_QUOTE", repair_attempted=True),
        B=dict(status="MISSING_QUOTE"),
    )
    assert screen_queue(x, tmp_path, "d1")["queued"] == 2
    assert repair_order(list(x), tmp_path) == ["B", "A"]
    x["A"]["status"] = "NO_SIGNAL"
    assert screen_queue(x, tmp_path, "d2") == dict(
        total=2, decided=1, queued=1, resolved=1, oldest=2
    )


def test_chart_cross_session_refused():
    ts = [
        int(d.timestamp())
        for d in pd.bdate_range(
            end="2026-12-10 21:00", periods=65, tz="UTC", normalize=False
        )
    ]
    meta = dict(
        symbol="A",
        regularMarketTime=ts[-1],
        currency="USD",
        exchangeTimezoneName="America/New_York",
    )
    q = dict(meta, regularMarketPrice=20)
    data = dict(
        chart=dict(
            result=[
                dict(
                    meta=meta,
                    timestamp=ts,
                    indicators=dict(quote=[dict(close=[20] * 65, volume=[105] * 65)]),
                )
            ]
        )
    )
    assert not chart_fields(data, "A", "2026-12-09", q)
    assert chart_fields(data, "A", "2026-12-10", q)["averageDailyVolume3Month"] == 105
    assert not chart_fields(data, "A", "2026-12-10", dict(q, regularMarketPrice=25))


def test_forecast_guard():
    dt = "2026-12-11"
    r = dict(
        ticker="A", eps_forward=11, eps_period=1800835200, eps_source="YAHOO_FORWARD"
    )
    obs = dict(date="2026-11-10", estimates={"A": [10, "2027-01-25"]})
    assert revision(r, [obs], dt) == "MATCHED" and r["revision"] == pytest.approx(0.1)
    assert (
        revision(r, [obs, dict(date="2026-12-01", bars={"A": {"split": 2}})], dt)
        == "SPLIT"
    )
    assert "revision" not in r
    assert revision(dict(r, eps_period="2027-01-26"), [obs], dt) == "COLLECTING"
    assert revision(dict(r, eps_period="2025-01-25"), [obs], dt) == "NO_PERIOD_OR_EPS"


def test_cost_missing_and_hold():
    rows = [
        dict(sector="T", dollar_volume=1e7, spread_bps=v, spread_verified=True)
        for v in (2, 4, 6, 8, 10)
    ]
    rows.extend([dict(sector="T", dollar_volume=1e7), dict(sector="T", spread_bps=250)])
    estimate_costs(rows)
    assert rows[5]["cost_source"] == "SECTOR" and rows[5]["cost_spread"] == 6
    assert rows[5]["stress_spread"] == 8
    assert rows[6]["trade_hold"] and trading_cost({}, 10000, 10) > 0.01
    assert trading_cost(rows[5], 2000, 20) > 2 * trading_cost(rows[5], 2000, 10)


def test_fixed_windows_and_malformed_timing():
    days = [str(d.date()) for d in pd.bdate_range("2026-11-02", periods=23)]
    spy = {d: 0 for d in days}
    stock = dict(spy)
    stock[days[0]] = 0.1
    stock[days[1]] = -0.05

    def event(phase):
        return event_windows(
            dict(earnings_event=dict(phase=phase, date=days[0])), stock, spy
        )

    assert event("PRE")["1"]["total"] == pytest.approx(0.1)
    assert event("POST")["1"]["total"] == pytest.approx(-0.05)
    assert event("POST")["5"]["drift"] == pytest.approx(0)
    assert event("POST")["20"]["end"] == days[20]
    assert not event("UNKNOWN")
    del stock[days[3]]
    assert list(event("POST")) == ["1"]


def test_prior_consensus_only():
    row = dict(
        ticker="A",
        sector="T",
        earnings_event=dict(date="2026-12-10", phase="POST", actual=4),
    )
    prior = dict(
        date="2026-12-08",
        captured_at="2026-12-08T21:00:00Z",
        consensus={"A": dict(date="2026-12-10", mean=3, std=0.5)},
    )
    history = [
        prior,
        dict(
            prior,
            date="2026-12-10",
            captured_at="2026-12-10T21:00:00Z",
            consensus={"A": dict(date="2026-12-10", mean=4)},
        ),
    ]
    enrich_lab(dict(A=dict(row=row, returns={})), history, {}, "2026-12-11", {})
    assert row["surprise"] == pytest.approx(1 / 3)
    assert row["sue"] == 2


def test_ten_complete_months_no_current_signal():
    prices = {f"2026-{m:02d}-27": 100 + m for m in range(1, 12)}
    prices["2026-12-11"] = 50
    assert trend_signal(prices, "2026-12-11")["above"]
    del prices["2026-04-27"]
    assert trend_signal(prices, "2026-12-11") is None


def test_sleeves_deduplicate_and_gate():
    rows = [
        dict(
            ticker=str(t),
            gate="PASS",
            action="HOLD",
            st2=False,
            mom_12_2=t,
            op_proxy=1 / t,
            trade_hold=t == 7,
        )
        for t in range(1, 8)
    ]
    assert [r["ticker"] for r in ranked_candidates(rows, "BLEND_FULL")] == [
        "6",
        "1",
        "5",
        "2",
        "4",
        "3",
    ]


def days(mode):
    row = dict(
        ticker="A", sector="T", stop=92, pivot=99, confirmed=True, dollar_volume=1e8
    )
    return [
        dict(
            date=f"2026-12-0{i}",
            captured_at=f"2026-12-0{i}T22:00:00Z",
            bars=dict(A=dict(open=100, low=99, close=100)),
            ready=True,
            trend10=dict(above=True),
            targets={mode: [dict(row)]},
            execution=dict(A=dict(dollar_volume=1e8)),
            scored=["A"],
        )
        for i in (1, 2, 3, 4)
    ]


@pytest.mark.parametrize(
    "mode", ["BLEND_HALF", "BLEND_CASH", "BLEND_FIXED", "BLEND_FULL"]
)
def test_reduction_modes(mode):
    h = days(mode)
    h[1]["trend10"]["above"] = False
    p = replay(h, mode)
    tr = p["trade_ledger"][::-1]
    if mode == "BLEND_HALF":
        assert [t["action"] for t in tr] == ["BUY", "SELL_TRIM", "BUY_ADD"]
        assert tr[1]["shares"] == pytest.approx(tr[0]["shares"] / 2, abs=1)
        assert p["closed_count"] == 0
    elif mode == "BLEND_CASH":
        assert tr[1]["action"] == "SELL_EXIT"
    else:
        assert len(tr) == 1
    assert p["realized_pnl_usd"] + p["unrealized_pnl_usd"] == pytest.approx(
        p["equity_mtm"] - 100000, abs=0.02
    )
    for v in h:
        v["allow_entries"] = False
    assert not replay(h, mode)["trade_ledger"]


def test_vcp_stage_follow_and_fail():
    h = days("VCP_STAGED")
    h[1]["bars"]["A"].update(close=105)
    h[2]["bars"]["A"].update(open=105, low=97, close=98)
    p = replay(h, "VCP_STAGED")
    assert p["additions"] == 1 and p["failed_breakouts"] == 1 and p["closed_count"] == 1
    assert [t["action"] for t in p["trade_ledger"]] == ["SELL_EXIT", "BUY_ADD", "BUY"]
    for v in h:
        v["retired"] = ["VCP_STAGED"]
    assert not replay(h, "VCP_STAGED")["trade_ledger"]


def test_correlated_on_recent_only():
    a = {i: i for i in range(60)}
    b = {i: -i if i < 40 else i for i in a}
    assert correlated(a, b)


def test_role_evidence_and_expiry():
    text = "We face litigation concerning intellectual property rights."
    doc = dict(
        url="https://www.sec.gov/Archives/edgar/data/1045810/000104581026000101/x.htm",
        date="2026-12-09",
        excerpt=text,
        period="2026-10-25",
    )
    msg = dict(
        analysis="分析",
        moat="極高優勢",
        citations=[dict(url=doc["url"], role="moat", quote=text)],
    )
    memo, matched = _filing_memo(json.dumps(msg), [doc], require_roles=True)
    assert matched and "極高優勢" not in memo
    assert issuer_note("NVDA", [doc], "2026-12-11")["guidance"][
        "weekly_profit"
    ] == pytest.approx(-0.0035522)
    assert not issuer_note("NVDA", [doc], "2026-12-01")
    assert not issuer_note("NVDA", [dict(doc, period="2027-01-01")], "2027-01-12")


def test_release_requires_same_issuer_and_dated_item(monkeypatch):
    from app import public_sources as src
    from app import filing_index

    monkeypatch.setattr(filing_index, "pace", lambda: None)

    def download(url, size):
        assert "/data/123/" in url
        if url.endswith("index.html"):
            return (
                b'<tr><td><a href="/a/file.htm">original</a></td><td>EX-99.1</td></tr>'
            )
        return b"<p>Revenue is expected to be $10 billion for the coming fiscal quarter.</p>"

    monkeypatch.setattr(src, "download", download)
    recent = dict(
        form=["8-K"],
        filingDate=["2026-12-10"],
        items=["2.02"],
        accessionNumber=["0000000123-26-000001"],
    )
    assert not src.earnings_release(recent, 123, "2026-12-09")
    assert "expected" in src.earnings_release(recent, 123, "2026-12-11")["excerpt"]


def test_bill_carry_only_after_actual_weak_open():
    h = days("BLEND_CASH")
    h[0]["trend10"]["above"] = False
    h[0]["bill"] = dict(date=h[0]["date"], discount_pct=4.2)
    h[1]["bill"] = dict(date=h[1]["date"], discount_pct=12)
    p = replay(h[:2], "BLEND_CASH")
    assert p["bill_income_usd"] == 0
    p = replay(h[:3], "BLEND_CASH")
    assert p["bill_income_usd"] == round(100000 * 0.042 / (360 - 91 * 0.042), 2)
    assert p["bill_sessions"] == 1 and not p["unavailable_sessions"]
    assert p["realized_pnl_usd"] == p["bill_income_usd"]
    h[0]["bill"]["date"] = h[1]["date"]
    p = replay(h, "BLEND_CASH")
    assert p["unavailable_sessions"] == [h[1]["date"]] and p["bill_sessions"] == 0


def test_dated_calendar_and_analysts():
    from app.earnings_calendar import read_calendar, add_sample_size

    df = pd.DataFrame(
        {
            "Reported EPS": [2.68, None],
            "EPS Estimate": [2.48, 2.87],
            "Surprise(%)": [8.28, None],
        },
        index=pd.to_datetime(["2026-11-17 16:00", "2027-02-24 16:00"]).tz_localize(
            "America/New_York"
        ),
    )
    observed = pd.Timestamp("2026-12-14T10:00Z")
    r = read_calendar(df, "2026-12-11", observed)
    assert r["event_info"]["phase"] == "POST" and r["event_info"][
        "surprise"
    ] == pytest.approx(0.0828)
    assert r["next_consensus"]["date"] == "2027-02-24"
    add_sample_size(
        r["next_consensus"],
        pd.DataFrame(
            [dict(numberOfAnalysts=43, currency="USD", avg=2.86706)], index=["0q"]
        ),
    )
    assert r["next_consensus"]["analysts"] == 43
    assert "event_info" not in read_calendar(df, "2026-11-16", observed)
    assert "next_consensus" not in read_calendar(
        df, "2026-12-11", pd.Timestamp("2027-02-24T10:00Z")
    )


def test_relative_drift_needs_five_closes_after_reaction():
    dates = [str(d.date()) for d in pd.bdate_range("2026-11-02", periods=7)]

    def run(n):
        spy = dict.fromkeys(dates[:n], 100)
        spy["2026-10-30"] = 100
        sox = dict(spy)
        sox[dates[1]] = 110
        for day in dates[2:n]:
            sox[day] = 110
        if n == 7:
            sox[dates[6]] = 121
        row = dict(
            ticker="S",
            sector="T",
            peer_group="Semiconductors",
            earnings_event=dict(date=dates[0], phase="POST"),
        )
        stock = dict.fromkeys(dates[1:n], 0)
        stock[dates[1]] = 0.2
        if n == 7:
            stock[dates[6]] = 0.04
        enrich_lab(
            dict(S=dict(row=row, returns=stock)),
            [],
            {},
            dates[-1],
            dict(spy_prices=spy, sox_prices=sox),
        )
        return row["windows"]["5"]

    assert run(6)["drift"] is None
    result = run(7)
    assert result["drift"] == pytest.approx(0.04)
    assert result["drift_vs_sector"] == pytest.approx(-0.06)
    assert result["vs_sector"] == pytest.approx(0.10)


def test_treasury_exact_day_discount_only(monkeypatch):
    import httpx
    from app.benchmarks import treasury_bill

    source = (
        'Date,"13 WEEKS BANK DISCOUNT","13 WEEKS COUPON EQUIVALENT"\n'
        "12/14/2026,4.50,4.60\n12/11/2026,4.26,4.36\n12/10/2026,4.25,4.35\n"
    )

    def reply(url, **kwargs):
        return httpx.Response(200, request=httpx.Request("GET", url), text=source)

    monkeypatch.setattr(httpx, "get", reply)
    day = "2026-12-11"
    bill = treasury_bill(day, {day: 4.245})
    assert bill["source"] == "US_TREASURY_13W" and bill["discount_pct"] == 4.26
    source = source.replace("4.26", "N/A")
    assert treasury_bill(day, {day: 4.245}) == dict(
        source="^IRX", date=day, discount_pct=4.245
    )
    assert treasury_bill(day, {"2026-12-10": 4.25}) is None


def test_intraday_keeps_full_screen_and_frozen_closes_separate(tmp_path, monkeypatch):
    from app import market_scanner as m
    import gzip

    monkeypatch.setenv("SCAN_PENDING_PATH", str(tmp_path / "pending.json"))
    (tmp_path / "scans").mkdir()
    now = pd.Timestamp("2026-12-14T10:10:00-05:00")
    prev = pd.Timestamp("2026-12-11T16:00:00-05:00")
    roster = {str(i): {"venue": "NASDAQ"} for i in range(25)}
    records = {
        t: dict(
            price=10,
            quote_time=prev.timestamp(),
            currency="USD",
            volume_3m=1e6,
            market_cap=3e8,
            pe=12,
            eps=1,
            in_directory=True,
        )
        for t in roster
    }
    with gzip.open(tmp_path / "scans" / "1.json.gz", "wt") as out:
        json.dump(
            dict(
                date="2026-12-11",
                captured_at=prev.isoformat(),
                audit=dict(
                    quote_reference_session="2026-12-11",
                    session_confirmed=True,
                    total_exchange_equities=25,
                    decisions=records,
                ),
            ),
            out,
        )
    roster["NEW"] = {"venue": "NYSE"}
    quotes = {
        t: dict(
            symbol=t,
            regularMarketTime=now.timestamp(),
            regularMarketPrice=20,
            currency="USD",
            marketCap=10,
        )
        for t in roster
    }
    panel = m._screen_panel(roster, quotes, "2026-12-14", {}, 1, 1, len(quotes), None)
    close = m._separate_intraday(panel, roster, now)
    assert len(close["decisions"]) == close["intraday"]["total"] == 26
    assert close["decisions"]["NEW"]["status"] == "MISSING_QUOTE"
    assert close["decisions"]["NEW"]["intraday"]["price"] == 20
    assert (
        close["decisions"]["1"]["price"] == 10
        and close["decisions"]["1"]["status"] == "QUALIFIED"
    )
    assert close["decisions"]["1"]["intraday"]["status"] == "BELOW_LIQUIDITY"
    assert close["quote_reference_session"] == "2026-12-11"
    assert m._separate_intraday(panel, roster, now.replace(hour=18)) is panel
