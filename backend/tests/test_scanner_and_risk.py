from __future__ import annotations

import sys
from pathlib import Path

from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def test_scanner_daily_auto_guarantee_and_5layer_risk_control(tmp_path: Path, monkeypatch):
    db_file = tmp_path / "scanner_risk.db"
    monkeypatch.setenv("QUANT_DB_PATH", str(db_file))

    from app.db import get_connection
    from app.main import app, bootstrap_database
    from app.market_scanner import ensure_daily_scan_executed

    bootstrap_database()

    # Verify daily auto-scan runs immediately when no prior scan exists today
    with get_connection(db_file) as conn:
        auto_1 = ensure_daily_scan_executed(conn, live_network=False)
        assert auto_1["ran"] is True
        assert auto_1["scan"]["funnel"]["sec_exchange_total"] >= 7000
        assert auto_1["scan"]["funnel"]["liquid_universe_count"] >= 15

        # Calling immediately again on the same day should NOT duplicate unless next_scan_at elapsed
        auto_2 = ensure_daily_scan_executed(conn, live_network=False)
        assert auto_2["ran"] is False
        assert auto_2["reason"] == "ALREADY_SCANNED_TODAY"

        # Simulate yesterday's scan date -> must auto-trigger again
        conn.execute("UPDATE scan_schedule_config SET last_scan_date = '2026-12-09' WHERE id = 1")
        auto_3 = ensure_daily_scan_executed(conn, live_network=False)
        assert auto_3["ran"] is True

    with TestClient(app) as client:
        st = client.get("/api/scanner/status")
        assert st.status_code == 200
        st_json = st.json()
        assert st_json["schedule"]["daily_quota_met"] is True
        assert st_json["schedule"]["scans_completed_today"] >= 2
        assert st_json["latest_run"]["prime_resonance_count"] >= 3

        # Manual offline sweep
        manual = client.post(
            "/api/scanner/run",
            json={"scope": "US_FULL_MARKET", "batch_limit": 20, "live_network": False},
        )
        assert manual.status_code == 200
        assert manual.json()["trigger_type"] == "MANUAL_SWEEP"
        assert len(manual.json()["top_candidates"]) >= 5

        # Update schedule frequency
        sched_upd = client.post(
            "/api/scanner/schedule",
            json={"enabled": True, "frequency_mode": "TWICE_DAILY", "preferred_utc_hour": 21, "preferred_utc_minute": 30},
        )
        assert sched_upd.status_code == 200
        assert sched_upd.json()["schedule"]["frequency_mode"] == "TWICE_DAILY"

        # 5-Layer Risk Dashboard initial check
        rk = client.get("/api/risk/dashboard")
        assert rk.status_code == 200
        rk_json = rk.json()
        assert rk_json["portfolio_heat"]["open_heat_pct"] > 0
        assert rk_json["var_and_stress"]["var_95_1d_usd"] > 0
        assert rk_json["var_and_stress"]["overnight_gap_1_35r_usd"] >= rk_json["var_and_stress"]["all_stops_1_0r_usd"]
        assert len(rk_json["sector_exposure"]) >= 2

        # Tighten single-position cap -> gatekeeper clamps requested large order
        pol_tight = client.post(
            "/api/risk/policy",
            json={
                "max_portfolio_heat_pct": 6.0,
                "max_single_position_pct": 10.0,
                "max_sector_exposure_pct": 35.0,
                "drawdown_halt_pct": 8.0,
                "regime_override": "BULL_CONFIRMED",
            },
        )
        assert pol_tight.status_code == 200

        gk_clamp = client.post(
            "/api/risk/gatekeep",
            json={
                "ticker": "NVDA",
                "sector": "Information Technology",
                "entry_price": 100.0,
                "stop_loss": 95.0,
                "requested_shares": 250,
            },
        )
        assert gk_clamp.status_code == 200
        gk_data = gk_clamp.json()
        assert gk_data["clamped"] is True
        assert gk_data["approved_shares"] < 250
        assert any("POS_CAP" in r or "SECTOR_CAP" in r or "HEAT_CAP" in r for r in gk_data["clamp_reasons"])

        # Macro Regime BEAR_LOCKDOWN blocks new entries completely (0 approved shares)
        pol_bear = client.post(
            "/api/risk/policy",
            json={
                "max_portfolio_heat_pct": 6.0,
                "max_single_position_pct": 20.0,
                "max_sector_exposure_pct": 35.0,
                "drawdown_halt_pct": 8.0,
                "regime_override": "BEAR_LOCKDOWN",
            },
        )
        assert pol_bear.status_code == 200
        assert pol_bear.json()["shield_status"] == "DEFCON_1_HALT"

        gk_bear = client.post(
            "/api/risk/gatekeep",
            json={"ticker": "AAPL", "sector": "Information Technology", "entry_price": 180.0, "stop_loss": 170.0, "requested_shares": 50},
        )
        assert gk_bear.status_code == 200
        assert gk_bear.json()["approved"] is False
        assert gk_bear.json()["approved_shares"] == 0

        # Auto-derisk executes CRITICAL EXIT-01 alert (TRAP_M) & reduces portfolio heat
        derisk = client.post("/api/risk/auto-derisk")
        assert derisk.status_code == 200
        dr_json = derisk.json()
        assert "TRAP_M" in dr_json["closed_tickers"]
        assert dr_json["heat_after_pct"] <= dr_json["heat_before_pct"]
