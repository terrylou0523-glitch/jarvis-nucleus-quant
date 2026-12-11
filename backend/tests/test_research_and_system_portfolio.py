from __future__ import annotations

import sys
from pathlib import Path

from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def test_stock_research_dossier_ai_memo_user_crud_and_system_portfolio(tmp_path: Path, monkeypatch):
    db_file = tmp_path / "research_sys.db"
    monkeypatch.setenv("QUANT_DB_PATH", str(db_file))
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)

    from app.main import app, bootstrap_database

    bootstrap_database()

    with TestClient(app) as client:
        # 1. Deep stock dossier & holding horizon & moat analysis
        klac = client.get("/api/stocks/KLAC")
        assert klac.status_code == 200
        kd = klac.json()
        assert "research" in kd and "gatekeep" in kd
        assert kd["research"]["moat"]["rating"] == "WIDE"
        assert len(kd["research"]["moat"]["sources"]) >= 2
        assert len(kd["research"]["playbook"]["steps"]) >= 3
        assert "個月" in kd["research"]["playbook"]["holding_horizon"]

        trap = client.get("/api/stocks/TRAP_M")
        assert trap.status_code == 200
        td = trap.json()
        assert td["research"]["moat"]["rating"] == "NONE"
        assert "0 天" in td["research"]["playbook"]["holding_horizon"]

        # 2. AI Stock Memo endpoint (graceful built-in research fallback when GEMINI_API_KEY unset)
        memo = client.post("/api/ai/stock-memo", json={"ticker": "KLAC"})
        assert memo.status_code == 200
        md = memo.json()
        assert md["ai_source"] == "BUILT_IN_QUANT_RESEARCH"
        assert "KLAC" in md["memo_markdown"]

        # 3. Personal portfolio add, update, delete CRUD
        add_r = client.post(
            "/api/portfolio/positions",
            json={
                "ticker": "MLI",
                "engine_type": "RESONANCE",
                "strategy_tag": "MY_PERSONAL_CORE",
                "shares": 40,
                "entry_price": 75.50,
                "stop_loss": 70.00,
            },
        )
        assert add_r.status_code == 200
        pid = add_r.json()["position_id"]

        upd_r = client.put(
            f"/api/portfolio/positions/{pid}",
            json={"shares_held": 55, "avg_cost_basis": 76.20, "current_stop_loss": 71.50, "strategy_tag": "EDITED_CORE"},
        )
        assert upd_r.status_code == 200

        del_r = client.delete(f"/api/portfolio/positions/{pid}")
        assert del_r.status_code == 200
        assert del_r.json()["status"] == "deleted"

        # 4. Autonomous System Paper Portfolio (real-price replay backtest + live open holdings + trade ledger)
        sys_p = client.get("/api/system-portfolio")
        assert sys_p.status_code == 200
        sp = sys_p.json()
        assert sp["strategy_mode"] == "RESONANCE"
        assert len(sp["equity_curve"]) >= 20
        assert len(sp["trade_ledger"]) >= 1
        assert sp["equity_mtm"] > 0

        for strat in ("VALUE", "MM_VCP"):
            reb = client.post(
                "/api/system-portfolio/rebalance",
                json={"strategy_mode": strat, "lookback_days": 60, "initial_capital": 100000.0},
            )
            assert reb.status_code == 200
            rb = reb.json()
            assert rb["strategy_mode"] == strat
            assert len(rb["equity_curve"]) >= 20
            assert len(rb["trade_ledger"]) >= 1
