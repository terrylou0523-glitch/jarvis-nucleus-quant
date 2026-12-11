from __future__ import annotations

import sys
from pathlib import Path

from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def test_macro_overview_news_impact_and_full_market_audit(tmp_path: Path, monkeypatch):
    db_file = tmp_path / "macro_scan.db"
    monkeypatch.setenv("QUANT_DB_PATH", str(db_file))
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)

    from app.macro_news import _classify_news_headline
    from app.main import app, bootstrap_database

    bootstrap_database()

    # Verify news impact classifier accuracy
    bear = _classify_news_headline("S&P 500 Futures Dip Amid Fed Rate Hike Fears and Yield Surge", "CNBC", "LIVE")
    assert bear["direction"] == "BEARISH"
    assert bear["topic"] == "央行利率與通脹"
    assert bear["severity"] == "HIGH"

    bull = _classify_news_headline("Tech Stocks Rally as Cooling Inflation Boosts Rate Cut Optimism", "Yahoo", "LIVE")
    assert bull["direction"] == "BULLISH"

    with TestClient(app) as client:
        scan = client.post(
            "/api/scanner/run",
            json={"scope": "US_FULL_MARKET", "batch_limit": 20, "live_network": False},
        )
        assert scan.status_code == 200
        sj = scan.json()
        assert "full_market_audit" in sj
        assert sj["full_market_audit"]["total_exchange_equities"] >= 7000
        assert sj["funnel"]["pass1_liquid_total"] >= 3000

        macro = client.get("/api/macro/overview?live_network=false")
        assert macro.status_code == 200
        mj = macro.json()
        assert 5 <= mj["macro_tailwind_score"] <= 95
        assert "us_10y_pct" in mj["yield_curve"]
        assert len(mj["indices"]) >= 3
        assert len(mj["news"]) >= 2
        assert mj["full_market_breadth"]["pct_above_200sma"] > 0

        brief = client.post("/api/ai/macro-brief", json={"live_network": False})
        assert brief.status_code == 200
        assert brief.json()["ai_source"] == "BUILT_IN_MACRO_ENGINE"
        assert "順風指數" in brief.json()["brief_markdown"]

        # Verify production PWA & health routes
        assert client.get("/api/health").json() == {"status": "ok"}
        idx = client.get("/")
        assert idx.status_code == 200
        assert "J.A.R.V.I.S. NUCLEUS" in idx.text
        assert client.get("/manifest.json").status_code == 200
        assert client.get("/icon.svg").status_code == 200
        assert client.get("/sw.js").status_code == 200

