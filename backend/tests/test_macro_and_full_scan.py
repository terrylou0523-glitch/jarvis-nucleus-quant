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
        assert client.get("/apple-touch-icon.png").status_code == 200
        assert client.get("/icon-192.png").status_code == 200
        assert client.get("/icon-512.png").status_code == 200
        assert client.get("/sw.js").status_code == 200


def test_build_pages_pwa_bundle_and_patch_missing_quotes(tmp_path: Path, monkeypatch):
    import json
    import pandas as pd

    db_file = tmp_path / "pwa_bundle.db"
    out_dir = tmp_path / "dist_pages"
    monkeypatch.setenv("QUANT_DB_PATH", str(db_file))
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)

    from scripts import build_pages_pwa

    class _FakeTicker:
        def __init__(self, sym: str):
            self.sym = sym

        def history(self, period: str = "3mo", auto_adjust: bool = True):
            return pd.DataFrame({"Close": [100.0, 101.5, 103.0]})

    monkeypatch.setattr(build_pages_pwa.yf, "Ticker", _FakeTicker)

    patched = build_pages_pwa._patch_missing_quotes({"sector_rotation": [], "global_macro": []})
    assert len(patched["sector_rotation"]) == len(build_pages_pwa.SECTOR_ETFS)
    assert len(patched["global_macro"]) == len(build_pages_pwa.GLOBAL_MACRO_ASSETS)

    build_pages_pwa.build_pages_bundle(out_dir, live_network=False, batch_limit=4)

    for fname in ("index.html", "providers.html", "funds.html", "manifest.json", "icon.svg", "apple-touch-icon.png", "icon-192.png", "icon-512.png", "sw.js", ".nojekyll"):
        assert (out_dir / fname).exists()

    built_html = (out_dir / "index.html").read_text(encoding="utf-8")
    built_sw = (out_dir / "sw.js").read_text(encoding="utf-8")
    assert 'id="futu-import-modal"' in built_html
    assert 'id="btn-futu-import"' in built_html
    assert 'id="futu-api-base"' in built_html
    assert "empty_holdings" in built_html
    assert "jarvis-nucleus-v3-pages-9" in built_sw
    assert "url.origin !== self.location.origin" in built_sw

    html_lines = built_html.splitlines()
    meta_line = next(l for l in html_lines if "window.__META__ =" in l)
    stocks_line = next(l for l in html_lines if "window.__STOCKS__ =" in l)

    meta = json.loads(meta_line.split("window.__META__ =", 1)[1].strip().rstrip(";"))
    stocks = json.loads(stocks_line.split("window.__STOCKS__ =", 1)[1].strip().rstrip(";"))

    import gzip
    snapshot = json.loads(gzip.decompress((out_dir / "jarvis-data.json.gz").read_bytes()))
    assert snapshot == {"meta": meta, "stocks": stocks}
    for key in ("my-sub-futu", "dd-futu", "my-sub-holdings", "my-sub-shield"):
        assert f'id="{key}"' in built_html
    assert "linkFutuWorkspace" not in built_html
    assert set(meta["backtest"]["strategies"].keys()) == {
        "RESONANCE",
        "MM_PROGRESSIVE",
        "MM_FIXED_1PCT",
        "VALUE_COMPOSITE",
    }
    for strat_data in meta["backtest"]["strategies"].values():
        assert "curve" in strat_data and len(strat_data["curve"]) > 0
        assert "delisted" in strat_data

    assert "curve_pts" in meta["system_portfolios"]["RESONANCE"]
    assert len(meta["system_portfolios"]["RESONANCE"]["curve_pts"]) > 0
    assert meta["portfolio"]["positions"] == []
    assert meta["portfolio"]["alerts"] == []

    assert len(stocks) > 0
    for stk in stocks.values():
        assert {"row", "dcfInputs", "fBits", "st2Bits", "beneish", "waves", "bars", "barDates", "res"} <= set(stk.keys())
        assert len(stk["bars"]) > 0
        assert isinstance(stk["bars"][0][0], (int, float))
        assert len(stk["barDates"]) == 2
        assert bool(stk["res"]["biz"].strip())


def test_gemini_fallback_chain_and_thought_filtering(monkeypatch):
    import json
    import urllib.error
    import urllib.request

    from app import ai_analyst

    monkeypatch.setenv("GEMINI_API_KEY", "dummy-test-key")
    called_urls: list[str] = []

    class _FakeResponse:
        def __init__(self, payload: dict):
            self._raw = json.dumps(payload).encode("utf-8")

        def read(self) -> bytes:
            return self._raw

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

    def _fake_urlopen(req, timeout=25):
        called_urls.append(req.full_url)
        if "gemini-3.8-flash" in req.full_url:
            raise urllib.error.HTTPError(req.full_url, 404, "Not Found", {}, None)
        return _FakeResponse({
            "candidates": [{
                "content": {
                    "parts": [
                        {"thought": True, "text": "Internal reasoning should be skipped."},
                        {"text": "1) 宏觀診斷：美股維持防守節奏。\n2) 倉位建議：控制總曝險。"},
                    ]
                }
            }]
        })

    monkeypatch.setattr(urllib.request, "urlopen", _fake_urlopen)

    out = ai_analyst.generate_macro_ai_brief({
        "macro_tailwind_score": 45,
        "macro_verdict": "震盪拉鋸",
        "yield_curve": {"us_10y_pct": 4.25, "us_3m_pct": 4.24, "spread_bps": 1.0, "status": "Flat"},
        "full_market_breadth": {"pct_above_200sma": 48.0, "advancing": 2500, "declining": 2700},
        "sector_rotation": [{"label": "科技", "chg_1m_pct": -2.1}],
        "news_summary": {"sentiment_label": "MIXED", "bullish_count": 2, "bearish_count": 2},
        "news": [{"title": "Fed holds steady"}],
    })

    assert len(called_urls) == 2
    assert out["ai_source"] == "GEMINI_LIVE:gemini-3.5-flash-lite"
    assert out["gemini_available"] is True
    assert "Internal reasoning" not in out["brief_markdown"]
    assert "宏觀診斷" in out["brief_markdown"]



