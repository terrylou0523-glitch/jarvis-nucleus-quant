from types import SimpleNamespace
import json
import gzip
import sys
from pathlib import Path
from collections import Counter
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def test_queue_accounts_for_group_sizes_cache_and_waiting():
    from app.market_policy import fair_queue

    rows = [
        dict(ticker=tag + str(i), tag=tag, sector="A" if i % 2 else "B")
        for tag, n in (("X", 80), ("Y", 20))
        for i in range(n)
    ]
    groups = Counter(t[0] for t in list(fair_queue(rows, {}))[:40])
    assert groups["X"] >= 29 and groups["Y"] >= 7
    cache = {f"Y{i}" for i in range(15)}
    q = list(fair_queue(rows, {"X79": 5}, cache))
    assert q[0] == "X79" and sum(t[0] == "X" for t in q[:40]) >= 35
    assert set(q).isdisjoint(cache) and len(set(q)) == len(q) == 85
    assert list(fair_queue(list(reversed(rows)), {"X79": 5}, cache)) == q
    assert list(fair_queue(rows, {}, cache, cache))[1:5].count("Y15") == 1


def test_restore_only_dated_non_duplicate_fiscal_years(monkeypatch, tmp_path):
    from app.market_policy import reusable_statements
    from app.filing_index import restore_annual_rows

    monkeypatch.setenv("SCAN_PENDING_PATH", str(tmp_path / "pending.json"))
    (tmp_path / "scans").mkdir()

    def row(end, kind="FY"):
        return dict(
            ticker="A", period_end_date=end, period_type=kind, filing_date=None, id=4
        )

    old = [
        row("2026-06-30"),
        row("2026-09-30", "TTM"),
        row("2024-06-30"),
        row("2025-06-30"),
    ]
    with gzip.open(tmp_path / "scans/s.json.gz", "wt") as f:
        json.dump(dict(date="2026-12-10", financials={"A": old}), f)
    index = {
        "A": dict(
            checked="2026-12-11",
            reports=[
                ["2026-09-30", "2026-10-31", "10-Q"],
                ["2026-06-27", "2026-08-06", "10-K"],
                ["2024-06-30", "2026-12-13", "10-K"],
                ["2025-06-30", "2025-08-06", "10-Q"],
            ],
        )
    }
    repairs = {}
    reusable_statements("2026-12-11", index, repairs)
    stock = SimpleNamespace(financials_pit=[row("2026-09-30", "TTM")])
    recovered = restore_annual_rows(stock, repairs["A"])
    assert len(recovered) == 1 and "id" not in stock.financials_pit[1]
    assert stock.financials_pit[1]["filing_date"] == "2026-08-06"
    assert not restore_annual_rows(stock, repairs["A"])


def test_historical_cap_uses_matching_share_basis_only_after_restatement():
    from app.market_policy import historical_multiples

    stmt = dict(
        ticker="KLAC",
        period_end_date="2025-06-30",
        filing_date="2025-08-08",
        available_date="2025-08-08",
        shares_diluted=1320230000,
        ebit=1000000000,
    )

    def sample(day):
        return pd.DataFrame(
            dict(market_cap=[None, 130000000000], close_price=[91.48, 100]),
            index=pd.to_datetime(["2025-08-08", day]),
        )

    assert not historical_multiples(sample("2026-08-05"), [stmt])[0]
    used = []
    multiples, _ = historical_multiples(sample("2026-08-06"), [stmt], used)
    assert len(used) == 1 and abs(multiples[0] - 1320227000 * 91.48 / 1e9) < 1e-7
    assert not historical_multiples(
        sample("2026-12-11"), [{**stmt, "shares_diluted": 132023000}]
    )[0]


def test_gemini_retries_invalid_json_once_and_counts_usage(monkeypatch):
    from app import ai_analyst as ai

    monkeypatch.setenv("GEMINI_API_KEY", "unused-test-key")
    replies = iter(
        [
            "broken",
            json.dumps({"analysis": "資料有待核實", "audit": "盈利與現金流相符"}),
        ]
    )

    def fake(*args):
        ai._usage.set({"totalTokenCount": 45})
        return next(replies), "model"

    monkeypatch.setattr(ai, "_research_call", fake)
    memo = ai.generate_stock_ai_memo(
        {"ticker": "TEST"},
        {},
        None,
        {},
        dict(business_overview="b", moat={"sources": []}),
    )
    assert memo["attempts"] == 2 and memo["usage"]["totalTokenCount"] == 90
    assert memo["status"] == "LIVE_RESPONSE" and "broken" not in memo["memo_markdown"]
    assert not ai._extract_gemini_text(
        dict(
            candidates=[dict(content=dict(parts=[dict(thought=True, text="ignored")]))]
        )
    )


def test_same_session_recovery_rechecks_fresh_roster(monkeypatch, tmp_path):
    from app import market_scanner as scanner
    from app.session_quotes import recover_quotes
    from datetime import datetime, timezone

    now = datetime(2026, 12, 11, 22, 50, tzinfo=timezone.utc)
    monkeypatch.setenv("SCAN_PENDING_PATH", str(tmp_path / "pending.json"))
    (tmp_path / "scans").mkdir()

    def quote():
        return dict(
            status="NO_SIGNAL",
            price=25,
            market_cap=400000000,
            volume_3m=100000,
            pe=10,
            eps=1,
            in_directory=True,
            quote_time=now.timestamp(),
        )

    records = {str(i): quote() for i in range(25)}
    roster = {t: {} for t in records if t != "7"}
    roster["NEW"] = {}
    records["2"]["quote_time"] -= 86400
    panel = dict(
        date="2026-12-11",
        captured_at="2026-12-11T22:30:00Z",
        audit=dict(
            quote_reference_session="2026-12-11",
            session_confirmed=True,
            decisions=records,
            total_exchange_equities=len(records),
        ),
    )
    with gzip.open(tmp_path / "scans/a.json.gz", "wt") as f:
        json.dump(panel, f)
    monkeypatch.setattr(scanner, "listed_equities", lambda: roster)
    monkeypatch.setattr(scanner, "_now_utc", lambda: now)

    def fail(*args, **kwargs):
        raise OSError("unavailable")

    monkeypatch.setattr(scanner.yf, "screen", fail)
    result = scanner.scan_all_us_exchange_equities()
    assert result["quote_recovery"]["day"] == "2026-12-11"
    assert result["decisions"]["NEW"]["status"] == "MISSING_QUOTE"
    assert result["decisions"]["2"]["status"] == "STALE_QUOTE"
    assert result["decisions"]["3"]["status"] == "QUALIFIED"
    assert "7" not in result["decisions"]
    assert not recover_quotes(roster, now.replace(day=12))
    assert not recover_quotes(roster, now.replace(hour=15))
