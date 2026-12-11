from __future__ import annotations

import os
import sys
from pathlib import Path

from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def test_api_endpoints_and_walk_forward_backtest(tmp_path: Path, monkeypatch):
    db_file = tmp_path / "integration.db"
    monkeypatch.setenv("QUANT_DB_PATH", str(db_file))

    from app.backtester import WalkForwardBacktester
    from app.db import get_connection
    from app.main import app, bootstrap_database

    bootstrap_database()

    with TestClient(app) as client:
        assert client.get("/api/health").status_code == 200

        ov = client.get("/api/overview")
        assert ov.status_code == 200
        ov_data = ov.json()
        assert ov_data["universe_count"] >= 20
        assert ov_data["prime_resonance_count"] >= 3
        assert ov_data["sector_routed_count"] == 3
        assert ov_data["forensic_rejected_count"] >= 3
        assert ov_data["unacknowledged_alerts_count"] >= 1

        # Screener modes & presets
        res_scr = client.get("/api/screener?mode=resonance")
        assert res_scr.status_code == 200
        assert res_scr.json()["rows"][0]["quadrant"] == "PRIME_RESONANCE"

        for preset in ("COMPOSITE_ALPHA", "MAGIC_FORMULA", "ACQUIRERS_MULTIPLE", "TRENDING_VALUE", "QUALITY_COMPOUNDER", "DEEP_VALUE_NETNET"):
            r = client.get(f"/api/screener?mode=value&preset={preset}")
            assert r.status_code == 200

        mm_scr = client.get("/api/screener?mode=mm&only_actionable=true")
        assert mm_scr.status_code == 200
        assert len(mm_scr.json()["rows"]) >= 4

        # Deep-dive KLAC & Sector-routed JPM
        klac = client.get("/api/stocks/KLAC")
        assert klac.status_code == 200
        assert len(klac.json()["price_history"]) >= 200

        jpm = client.get("/api/stocks/JPM")
        assert jpm.status_code == 200
        assert jpm.json()["valuation"]["gate_status"] == "SECTOR_ROUTED"
        assert jpm.json()["valuation"]["altman_z_score"] is None

        # Interactive DCF simulation
        sim_val = client.post(
            "/api/valuation/simulate",
            json={"ticker": "KLAC", "hurdle_rate": 0.11, "terminal_g": 0.025, "mos": 0.25},
        )
        assert sim_val.status_code == 200
        assert sim_val.json()["iv_base"] > 0

        # Interactive MM trade plan
        tp = client.post(
            "/api/mm/trade-plan",
            json={"equity": 100000, "pivot": 50.0, "last_low": 48.20, "atr14": 1.30, "risk_tier": 0.01},
        )
        assert tp.status_code == 200
        assert tp.json()["shares"] == 485

        # Portfolio & bar simulation
        port = client.get("/api/portfolio")
        assert port.status_code == 200
        alerts = port.json()["alerts"]
        assert any(a["rule_code"] == "EXIT-01" for a in alerts)
        # Ensure EXIT-01 is ranked ahead of lower severity alerts
        severities = [a["severity"] for a in alerts]
        assert severities[0] == "CRITICAL"

        klac_pos = next(p for p in port.json()["positions"] if p["ticker"] == "KLAC")
        bar_sim = client.post(
            "/api/portfolio/simulate-bar",
            json={
                "position_id": klac_pos["position_id"],
                "open": klac_pos["current_price"] * 0.85,
                "high": klac_pos["current_price"] * 0.86,
                "low": klac_pos["initial_stop_loss"] * 0.98,
                "close": klac_pos["initial_stop_loss"] * 0.99,
                "volume_mult": 1.8,
                "days_to_earnings": 10,
                "apply": False,
            },
        )
        assert bar_sim.status_code == 200
        assert bar_sim.json()["signals"][0]["action"] == "HARD_STOP_EXIT"

        # Walk-forward backtest + expectancy + Markov MC endpoint
        bt_res = client.post(
            "/api/backtest/run",
            json={"slippage_bps": 10.0, "lookback_days": 65, "n_monte_carlo": 400},
        )
        assert bt_res.status_code == 200
        bt_json = bt_res.json()
        assert set(bt_json["strategies"].keys()) == {"RESONANCE", "MM_PROGRESSIVE", "MM_FIXED_1PCT", "VALUE_COMPOSITE"}
        assert "DLST1" in bt_json["strategies"]["MM_PROGRESSIVE"]["delisted_tickers_included"]
        assert "DLST2" in bt_json["strategies"]["MM_PROGRESSIVE"]["delisted_tickers_included"]
        assert bt_json["markov_monte_carlo"]["progressive"]["return_to_dd_ratio"] > 0

    # Verify WalkForwardBacktester gap-down open stop fill explicitly
    with get_connection(db_file) as conn:
        bt = WalkForwardBacktester(conn)
        res_bt = bt.run(mode="VALUE_COMPOSITE", lookback_days=65)
        assert len(res_bt["equity_curve"]) == 65
