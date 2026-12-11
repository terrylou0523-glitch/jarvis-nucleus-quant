"""Build a fresh self-contained J.A.R.V.I.S. NUCLEUS v3 iPhone 16 Pro PWA bundle.

Executes a genuine 100% full-US-market Pass-1 scan (NYSE/Nasdaq/AMEX), Pass-2
deep PIT/VCP scoring for dynamically discovered winners, live Global Macro &
News Impact refresh, and injects the updated snapshot into the static PWA.
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_DIR))

import yfinance as yf  # noqa: E402

from app.ai_analyst import generate_macro_ai_brief  # noqa: E402
from app.backtester import WalkForwardBacktester, compute_expectancy_matrices, run_markov_monte_carlo  # noqa: E402
from app.db import get_connection, init_db  # noqa: E402
from app.macro_news import GLOBAL_MACRO_SPECS, SECTOR_ETF_SPECS, fetch_global_macro_overview  # noqa: E402
from app.main import (  # noqa: E402
    api_macro_overview,
    bootstrap_database,
    get_overview,
    get_portfolio,
    get_screener,
    get_stock_deep_dive,
)
from app.market_scanner import get_scanner_status, run_full_market_scan  # noqa: E402
from app.risk_control import compute_risk_dashboard  # noqa: E402
from app.system_portfolio import run_system_portfolio_simulation  # noqa: E402


def _patch_missing_quotes(macro_overview: dict) -> dict:
    """Fill any sector/macro symbols that timed out in batch download using per-ticker lookup."""
    have_sec = {x["symbol"] for x in macro_overview.get("sector_rotation", [])}
    have_mac = {x["symbol"] for x in macro_overview.get("global_macro", [])}
    missing = [s for s in SECTOR_ETF_SPECS if s[0] not in have_sec] + [
        s for s in GLOBAL_MACRO_SPECS if s[0] not in have_mac
    ]
    if not missing:
        return macro_overview

    def _fetch_one(spec: tuple[str, str, str, str]) -> dict | None:
        sym, label, grp, unit = spec
        try:
            hist = yf.Ticker(sym).history(period="3mo", auto_adjust=True)
            if hist is None or hist.empty:
                return None
            closes = hist["Close"].dropna()
            if len(closes) < 2:
                return None
            px = float(closes.iloc[-1])
            p1 = float(closes.iloc[-2])
            p1m = float(closes.iloc[-min(22, len(closes))])
            sma50 = float(closes.tail(50).mean())
            sma200 = float(closes.tail(200).mean())
            return {
                "symbol": sym,
                "label": label,
                "group": grp,
                "unit": unit,
                "price": round(px, 2),
                "chg_1d_pct": round(((px / p1) - 1.0) * 100.0, 2) if p1 else 0.0,
                "chg_1m_pct": round(((px / p1m) - 1.0) * 100.0, 2) if p1m else 0.0,
                "sma50": round(sma50, 2),
                "sma200": round(sma200, 2),
                "above_50sma": px >= sma50,
                "above_200sma": px >= sma200,
                "dist_days_20d": None,
            }
        except Exception:
            return None

    with ThreadPoolExecutor(max_workers=6) as ex:
        results = [r for r in ex.map(_fetch_one, missing) if r]
    for r in results:
        if r["group"] == "Sector":
            macro_overview.setdefault("sector_rotation", []).append(r)
        else:
            macro_overview.setdefault("global_macro", []).append(r)
    return macro_overview


def build_pages_bundle(out_dir: Path, live_network: bool = True, batch_limit: int = 24) -> None:
    bootstrap_database()
    with get_connection() as conn:
        scan_res = run_full_market_scan(
            conn,
            trigger_type="DAILY_AUTO_PAGES",
            scope="US_FULL_MARKET",
            batch_limit=batch_limit,
            live_network=live_network,
        )
        scanner_status = get_scanner_status(conn, live_regime=live_network)
        risk_dash = compute_risk_dashboard(conn, live_regime=live_network)
        sys_ports = {}
        for mode in ("RESONANCE", "VALUE", "MM_VCP"):
            sys_ports[mode] = run_system_portfolio_simulation(
                conn, strategy_mode=mode, initial_capital=100000.0, lookback_days=65, persist=(mode == "RESONANCE")
            )
        bt = WalkForwardBacktester(conn).run_all(slippage_bps=10.0, lookback_days=65)

    overview = get_overview()
    as_of = overview["as_of_date"]
    portfolio = get_portfolio()
    macro_overview = _patch_missing_quotes(api_macro_overview(live_network=live_network))
    macro_brief = generate_macro_ai_brief(macro_overview)

    # Sync live regime across scanner_status and risk_dashboard if available
    idx_map = {x["symbol"]: x for x in macro_overview.get("indices", [])}
    if "SPY" in idx_map and "^VIX" in idx_map:
        spy = idx_map["SPY"]
        vix = idx_map["^VIX"]
        b200 = float(macro_overview.get("full_market_breadth", {}).get("pct_above_200sma", 50.0))
        if (not spy.get("above_200sma")) or float(vix.get("price", 15)) >= 24.0 or b200 < 35.0:
            reg_code, max_g, mult, allow, lbl = (
                "BEAR_LOCKDOWN", 20.0, 0.25, False, "空頭封鎖 · 禁止開新倉 (20% 防守上限)"
            )
        elif (not spy.get("above_50sma")) or float(vix.get("price", 15)) >= 18.0 or b200 < 50.0:
            reg_code, max_g, mult, allow, lbl = (
                "VOLATILE_CAUTION", 55.0, 0.5, True, "震盪警戒 · 減半注碼 (55% 總倉上限)"
            )
        else:
            reg_code, max_g, mult, allow, lbl = (
                "BULL_CONFIRMED", 100.0, 1.0, True, "多頭確認 · 全額出擊模式"
            )
        live_reg = {
            "source": "YAHOO_FINANCE_LIVE",
            "spy_close": spy["price"],
            "spy_sma50": spy["sma50"],
            "spy_sma200": spy["sma200"],
            "qqq_close": idx_map.get("QQQ", {}).get("price", 0),
            "qqq_sma50": idx_map.get("QQQ", {}).get("sma50", 0),
            "iwm_close": idx_map.get("IWM", {}).get("price", 0),
            "vix_close": vix["price"],
            "dist_days_20d": spy.get("dist_days_20d", 0),
            "breadth_above_200sma_pct": b200,
            "natural_regime": reg_code,
            "regime": reg_code,
            "override_active": False,
            "max_gross_exposure_pct": max_g,
            "risk_multiplier": mult,
            "new_entries_allowed": allow,
            "label_zh": lbl,
        }
        scanner_status["regime"] = live_reg
        risk_dash["regime"] = live_reg

    presets = {}
    for p in ("COMPOSITE_ALPHA", "MAGIC_FORMULA", "ACQUIRERS_MULTIPLE", "TRENDING_VALUE", "QUALITY_COMPOUNDER", "DEEP_VALUE_NETNET"):
        scr = get_screener(mode="value", preset=p, sector="ALL", as_of_date=as_of, only_forensic_pass=False, only_actionable=False, min_market_cap=0, min_dollar_vol=0)
        presets[p] = [r["ticker"] for r in scr["rows"]]

    all_rows = get_screener(mode="resonance", preset="COMPOSITE_ALPHA", sector="ALL", as_of_date=as_of, only_forensic_pass=False, only_actionable=False, min_market_cap=0, min_dollar_vol=0)["rows"]
    stocks_payload = {}
    for row in all_rows:
        tk = row["ticker"]
        dd = get_stock_deep_dive(tk, as_of_date=as_of)
        v = dd["valuation"]
        m = dd["mm_signal"] or {}
        res = dd["research"] or {}
        hist = dd.get("price_history") or []
        stocks_payload[tk] = {
            "row": {
                "ticker": tk,
                "name": row["company_name"],
                "sector": row["gics_sector"],
                "price": row["price"],
                "mcap": row["market_cap"],
                "beta": row.get("beta", 1.0),
                "gate": row["gate_status"],
                "action": row["action_signal"],
                "quad": row["quadrant"],
                "res_score": row["resonance_score"],
                "total_score": row["total_score"],
                "p_iv": row["price_to_iv_ratio"],
                "iv_base": row["iv_base"],
                "f_score": row["piotroski_f_score"],
                "m_score": row["beneish_m_score"],
                "z_score": row["altman_z_score"],
                "rs": row["rs_rank"],
                "st2": bool(row["trend_template_pass"]),
                "vcp_p": bool(row["vcp_pass"]),
                "vcp_s": row["vcp_score_100"],
                "pivot": row.get("pivot_price"),
                "stop": row.get("stop_loss"),
                "buy_max": row.get("buy_zone_max"),
            },
            "val": v,
            "mm": m,
            "res": res,
            "bars": [[b["trade_date"][5:], b["close"], b["sma50"], b["sma200"], b["volume"]] for b in hist[-90:]],
        }

    meta_payload = {
        "as_of_date": as_of,
        "overview": overview,
        "presets": presets,
        "f_labels": [
            ["F1", "ROA > 0"], ["F2", "CFO > 0"], ["F3", "ROA 改善"], ["F4", "CFO > 淨利"],
            ["F5", "槓桿下降"], ["F6", "流動比改善"], ["F7", "無稀釋增發"], ["F8", "毛利率提升"], ["F9", "資產週轉提升"],
        ],
        "st2_keys": [
            "1_price_gt_sma150_200", "2_sma150_gt_sma200", "3_sma200_uptrend_1m", "4_sma50_gt_sma150_200",
            "5_price_gt_sma50", "6_above_52w_low", "7_within_25pct_52w_high", "8_rs_rank_ge_70",
        ],
        "portfolio": portfolio,
        "backtest": {
            "strategies": bt,
            "matrices": compute_expectancy_matrices(),
            "mc": run_markov_monte_carlo(n_paths=400, n_trades=120),
        },
        "scanner_status": scanner_status,
        "risk_dashboard": risk_dash,
        "system_portfolios": sys_ports,
        "full_market_audit": scan_res.get("full_market_audit") or {},
        "macro_overview": macro_overview,
        "macro_brief": macro_brief,
    }

    static_dir = BACKEND_DIR / "app" / "static"
    out_dir.mkdir(parents=True, exist_ok=True)
    for asset in ("manifest.json", "icon.svg", "sw.js"):
        shutil.copy2(static_dir / asset, out_dir / asset)
    (out_dir / ".nojekyll").write_text("", encoding="utf-8")

    template_lines = (static_dir / "index.html").read_text(encoding="utf-8").splitlines(True)
    idx_meta = next(i for i, l in enumerate(template_lines) if "window.__META__ =" in l)
    idx_stocks = next(i for i, l in enumerate(template_lines) if "window.__STOCKS__ =" in l)
    template_lines[idx_meta] = "    window.__META__ = " + json.dumps(meta_payload, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/") + ";\n"
    template_lines[idx_stocks] = "    window.__STOCKS__ = " + json.dumps(stocks_payload, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/") + ";\n"
    (out_dir / "index.html").write_text("".join(template_lines), encoding="utf-8")
    print(f"Built PWA bundle in {out_dir}: {len(stocks_payload)} stocks, audit={meta_payload['full_market_audit'].get('tickers_actually_evaluated')}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--out-dir", type=Path, default=BACKEND_DIR / "app" / "static")
    parser.add_argument("--offline", action="store_true")
    parser.add_argument("--batch-limit", type=int, default=24)
    args = parser.parse_args()
    build_pages_bundle(args.out_dir, live_network=not args.offline, batch_limit=args.batch_limit)
