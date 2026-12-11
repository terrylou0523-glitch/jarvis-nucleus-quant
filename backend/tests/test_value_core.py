from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.db import compute_available_date, get_connection, init_db, query_pit_financials
from app.providers.seed_provider import seed_database
from app.resonance_engine import run_scoring_pipeline
from app.value_core import (
    calc_altman_z_score,
    calc_beneish_m_score,
    calc_piotroski_f_score,
    calc_sloan_accruals,
    evaluate_value_exits,
    score_universe_value,
    solve_reverse_dcf,
    two_stage_dcf_per_share,
)


def test_pit_available_date_zero_lookahead(tmp_path: Path):
    assert compute_available_date("2025-12-31", None) == "2026-03-31"
    assert compute_available_date("2025-12-31", "") == "2026-03-31"
    assert compute_available_date("2025-12-31", "2026-02-18") == "2026-02-18"

    db_file = tmp_path / "pit_test.db"
    init_db(db_file)
    with get_connection(db_file) as conn:
        conn.execute(
            "INSERT INTO securities (ticker, company_name, exchange, gics_sector) VALUES ('TEST', 'Test Corp', 'NASDAQ', 'Industrials')"
        )
        # 2024 FY visible on 2025-03-31; 2025 FY with null filing_date -> visible 2026-03-31
        for yr, fdate in [(2024, "2025-02-20"), (2025, None)]:
            p_end = f"{yr}-12-31"
            avail = compute_available_date(p_end, fdate)
            conn.execute(
                """
                INSERT INTO financial_statements_pit
                (ticker, period_type, period_end_date, filing_date, available_date, revenue, net_income)
                VALUES ('TEST', 'FY', ?, ?, ?, ?, ?)
                """,
                (p_end, fdate, avail, 1000.0 + yr, 100.0 + yr),
            )

        # Query as of 2026-02-01: must NOT see 2025-12-31 statement yet!
        early = query_pit_financials(conn, "TEST", "2026-02-01", ("FY",))
        assert len(early) == 1
        assert early[0]["period_end_date"] == "2024-12-31"

        # Query as of 2026-04-01: now 2025-12-31 (available 2026-03-31) IS visible
        later = query_pit_financials(conn, "TEST", "2026-04-01", ("FY",))
        assert len(later) == 2
        assert later[0]["period_end_date"] == "2025-12-31"


def test_sector_routing_banks_and_reits(tmp_path: Path):
    db_file = tmp_path / "sector_test.db"
    init_db(db_file)
    with get_connection(db_file) as conn:
        seed_database(conn)
        run_scoring_pipeline(conn)

        jpm = dict(conn.execute("SELECT * FROM valuation_and_scores WHERE ticker = 'JPM' ORDER BY as_of_date DESC LIMIT 1").fetchone())
        reit = dict(conn.execute("SELECT * FROM valuation_and_scores WHERE ticker = 'O' ORDER BY as_of_date DESC LIMIT 1").fetchone())
        util = dict(conn.execute("SELECT * FROM valuation_and_scores WHERE ticker = 'NEE' ORDER BY as_of_date DESC LIMIT 1").fetchone())

        assert jpm["gate_status"] == "SECTOR_ROUTED"
        assert jpm["altman_z_score"] is None
        assert jpm["ev_ebit"] is None
        assert jpm["routed_metric_name"] == "P/B (ROE)"

        assert reit["gate_status"] == "SECTOR_ROUTED"
        assert reit["altman_z_score"] is None
        assert reit["ev_ebit"] is None
        assert reit["routed_metric_name"] == "P/FFO"

        assert util["gate_status"] == "SECTOR_ROUTED"
        assert util["altman_z_score"] is None


def test_solve_reverse_dcf_negative_and_positive_fcf():
    # Negative or zero FCF must safely return None
    assert solve_reverse_dcf(current_price=50.0, fcf_per_share=-2.5, net_cash_per_share=5.0) is None
    assert solve_reverse_dcf(current_price=50.0, fcf_per_share=0.0, net_cash_per_share=5.0) is None
    assert solve_reverse_dcf(current_price=0.0, fcf_per_share=3.0, net_cash_per_share=0.0) is None

    # Positive FCF: construct known price at g1=0.10 and recover ~0.10
    fcf_ps = 4.0
    net_cash_ps = 3.0
    known_price = two_stage_dcf_per_share(fcf_ps, g1=0.10, hurdle_rate=0.10, terminal_g=0.025) + net_cash_ps
    recovered_g = solve_reverse_dcf(known_price, fcf_ps, net_cash_ps, hurdle_rate=0.10, terminal_g=0.025)
    assert recovered_g is not None
    assert abs(recovered_g - 0.10) < 0.001


def test_exit_01_strict_priority_over_exit_02_and_05():
    position = {
        "ticker": "BADCO",
        "strategy_tag": "COMPOSITE",
        "shares_held": 1000.0,
    }
    valuation = {
        "gate_status": "REJECTED_TRAP",
        "beneish_m_score": -1.45,  # > -1.78 -> triggers EXIT-01
        "altman_z_score": 1.40,    # < 1.81 -> triggers EXIT-01
        "piotroski_f_score": 2,    # <= 3 -> triggers EXIT-01
        "iv_base": 50.0,
        "total_score": 30.0,
    }
    # Current price $80 triggers EXIT-02 (>= 1.35 * 50) AND weight = 80k / 100k = 80% > 15% (EXIT-05)
    alerts = evaluate_value_exits(
        position=position,
        valuation=valuation,
        current_price=80.0,
        total_portfolio_value=100_000.0,
        days_held=200,
    )
    assert len(alerts) >= 2
    assert alerts[0]["rule_code"] == "EXIT-01"
    assert alerts[0]["severity"] == "CRITICAL"
    assert alerts[0]["sell_pct"] == 1.0
    assert alerts[0]["priority"] < alerts[1]["priority"]


def test_forensic_gates_and_piotroski():
    prev = {
        "revenue": 1000, "gross_profit": 400, "accounts_receivable": 100,
        "current_assets": 500, "ppe_net": 300, "total_assets": 1000,
        "depreciation_amort": 50, "sga_expense": 150, "current_liabilities": 250,
        "long_term_debt": 200, "total_liabilities": 500, "net_income": 80, "cfo": 90,
        "shares_diluted": 100, "ebit": 110, "retained_earnings": 300,
    }
    curr_healthy = {
        "revenue": 1150, "gross_profit": 483, "accounts_receivable": 110,
        "current_assets": 600, "ppe_net": 320, "total_assets": 1050,
        "depreciation_amort": 52, "sga_expense": 165, "current_liabilities": 240,
        "long_term_debt": 150, "total_liabilities": 440, "net_income": 120, "cfo": 145,
        "shares_diluted": 98, "ebit": 160, "retained_earnings": 400,
    }
    f_score, details = calc_piotroski_f_score([curr_healthy, prev])
    assert f_score == 9
    assert len(details) == 9
    assert calc_beneish_m_score(curr_healthy, prev)["status"] == "SAFE"
    assert calc_altman_z_score(curr_healthy, market_cap=2500)["status"] == "SAFE"
    assert calc_sloan_accruals(curr_healthy, prev)["status"] == "EXCELLENT"
