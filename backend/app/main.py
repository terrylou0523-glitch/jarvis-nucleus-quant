from __future__ import annotations

import asyncio
import json
import math
import os
import logging
import gzip
import shutil
import tempfile
import threading
from copy import deepcopy
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from typing import Any

import pandas as pd
from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from app.forward_research import replay
from app.ai_analyst import generate_macro_ai_brief, generate_stock_ai_memo
from app.backtester import WalkForwardBacktester, compute_expectancy_matrices, run_markov_monte_carlo
from app.db import get_db_path, get_connection, init_db, query_pit_financials
from app.macro_news import fetch_global_macro_overview
from app.market_scanner import ensure_daily_scan_executed, get_scanner_status, run_full_market_scan
from app.mm_core import (
    DailyBar,
    MMPosition,
    ProgressiveRiskManager,
    apply_exit_orders,
    compute_technical_indicators,
    compute_trade_plan,
    evaluate_exit_signals,
)
from app.providers.external_api_provider import EODHDProvider, FMPProvider, PolygonProvider
from app.providers.seed_provider import seed_database
from app.providers.yfinance_provider import YFinanceProvider
from app.resonance_engine import classify_resonance, refresh_portfolio_exit_alerts, run_scoring_pipeline
from app.risk_control import compute_risk_dashboard, execute_auto_derisk, gatekeep_order
from app.stock_research import build_stock_research_dossier
from app.system_portfolio import get_system_portfolio, run_system_portfolio_simulation
from app.value_core import (
    calc_beneish_m_score,
    dcf_cash_flow,
    filter_by_value_preset,
    solve_reverse_dcf,
    two_stage_dcf_per_share,
)

STATIC_DIR = Path(__file__).resolve().parent / "static"


_scan_lock = threading.Lock()


def _published_dir() -> Path:
    return Path(get_db_path()).with_suffix(".pages")


def _recent_observations(limit):
    paths=sorted((_published_dir()/"history"/"observations").glob("*.json.gz"))
    observations=[]
    for path in paths[-limit:]:
        with gzip.open(path,"rt") as stream:
            observations.append(json.load(stream))
    return observations


def _publish_backend_scan(scan):
    from scripts.build_pages_pwa import build_pages_bundle
    out = _published_dir()
    out.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent) as tmp:
        stage = Path(tmp)
        if (out/"history").exists():
            shutil.copytree(out/"history",stage/"history")
        build_pages_bundle(stage,live_network=True,scan_result=deepcopy(scan))
        # Replace the entry point only after its data and archived sources are in place.
        assets = sorted((p for p in stage.rglob("*") if p.is_file()),key=lambda p:p.name=="index.html")
        for asset in assets:
            target=out/asset.relative_to(stage)
            target.parent.mkdir(parents=True,exist_ok=True)
            asset.replace(target)


def _live_daily_scan_enabled() -> bool:
    return os.environ.get("LIVE_DAILY_SCAN", "false" if os.environ.get("PYTEST_CURRENT_TEST") else "true").strip().lower() in ("1", "true", "yes")


def bootstrap_database() -> None:
    init_db()
    with get_connection() as conn:
        seed_res = seed_database(conn)
        cnt = conn.execute("SELECT COUNT(*) AS c FROM valuation_and_scores").fetchone()["c"]
        if seed_res.get("seeded") or cnt == 0:
            run_scoring_pipeline(conn)


async def _daily_scan_loop() -> None:
    while True:
        try:
            live = _live_daily_scan_enabled()
            await asyncio.to_thread(_run_daily_scan_sync, live)
        except Exception:
            logging.exception("Daily market scan failed")
        await asyncio.sleep(300)


def _run_daily_scan_sync(live: bool) -> None:
    with _scan_lock:
        with get_connection() as conn:
            result = ensure_daily_scan_executed(conn, live_network=live)
        if live and result.get("scan"):
            _publish_backend_scan(result["scan"])


@asynccontextmanager
async def lifespan(_app: FastAPI):
    if _live_daily_scan_enabled():
        init_db()
    else:
        bootstrap_database()
    task = None
    if not os.environ.get("PYTEST_CURRENT_TEST"):
        task = asyncio.create_task(_daily_scan_loop())
    try:
        yield
    finally:
        if task is not None:
            task.cancel()


app = FastAPI(
    title="Quant Dual-Engine API (Value Investing + Superperformance MM VCP)",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173", "*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


class ValuationSimRequest(BaseModel):
    ticker: str
    as_of_date: str | None = None
    hurdle_rate: float = Field(0.10, ge=0.05, le=0.25)
    terminal_g: float = Field(0.025, ge=0.0, le=0.05)
    mos: float = Field(0.25, ge=0.05, le=0.65)
    custom_price: float | None = None


class TradePlanRequest(BaseModel):
    equity: float = Field(100000.0, gt=0)
    pivot: float = Field(..., gt=0)
    last_low: float = Field(..., gt=0)
    atr14: float = Field(..., ge=0)
    risk_tier: float = Field(0.01, ge=0.001, le=0.05)
    theta_max: float = Field(0.08, ge=0.02, le=0.20)
    c_max: float = Field(0.03, ge=0.0, le=0.10)
    w_max: float = Field(0.25, ge=0.05, le=0.50)
    entry_price: float | None = None


class NewPositionRequest(BaseModel):
    ticker: str
    engine_type: str = Field("RESONANCE", pattern="^(VALUE|MM_VCP|RESONANCE)$")
    strategy_tag: str = "RESONANCE"
    shares: float = Field(..., gt=0)
    entry_price: float = Field(..., gt=0)
    stop_loss: float | None = None
    entry_date: str | None = None


class SimulateBarRequest(BaseModel):
    position_id: int
    open: float = Field(..., gt=0)
    high: float = Field(..., gt=0)
    low: float = Field(..., gt=0)
    close: float = Field(..., gt=0)
    volume_mult: float = Field(1.0, ge=0.1, le=10.0)
    days_to_earnings: int | None = None
    apply: bool = False


class AlertActionRequest(BaseModel):
    action: str = Field(..., pattern="^(execute|acknowledge)$")
    reason: str | None = None


class FetchTickersRequest(BaseModel):
    tickers: list[str]


class ProviderSettingsRequest(BaseModel):
    active_provider: str = "seed_and_yfinance"
    account_equity: float | None = None
    api_keys: dict[str, str] | None = None


class BacktestRequest(BaseModel):
    slippage_bps: float = Field(10.0, ge=0.0, le=100.0)
    lookback_days: int = Field(80, ge=20, le=180)
    n_monte_carlo: int = Field(1000, ge=200, le=3000)


@app.get("/api/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


def _ensure_date_scored(conn, as_of_date: str | None) -> str:
    if not as_of_date:
        row = conn.execute("SELECT MAX(as_of_date) AS d FROM valuation_and_scores").fetchone()
        if row and row["d"]:
            return str(row["d"])
        res = run_scoring_pipeline(conn)
        return str(res["as_of_date"])

    cnt = conn.execute(
        "SELECT COUNT(*) AS c FROM valuation_and_scores WHERE as_of_date = ?",
        (as_of_date,),
    ).fetchone()["c"]
    if cnt == 0:
        res = run_scoring_pipeline(conn, as_of_date=as_of_date)
        return str(res["as_of_date"])
    return as_of_date


@app.get("/api/overview")
def get_overview(as_of_date: str | None = None) -> dict[str, Any]:
    with get_connection() as conn:
        target_dt = _ensure_date_scored(conn, as_of_date)
        dates_rows = conn.execute(
            """
            SELECT DISTINCT trade_date
            FROM daily_market_data
            ORDER BY trade_date DESC
            LIMIT 60
            """
        ).fetchall()
        available_dates = [r["trade_date"] for r in dates_rows]

        v_rows = conn.execute(
            "SELECT * FROM valuation_and_scores WHERE as_of_date = ?", (target_dt,)
        ).fetchall()
        m_rows = conn.execute(
            "SELECT * FROM mm_signals WHERE as_of_date = ?", (target_dt,)
        ).fetchall()
        m_map = {r["ticker"]: dict(r) for r in m_rows}

        prime_res = 0
        val_act = 0
        mm_ready = 0
        rejected = 0
        routed = 0
        for vr in v_rows:
            vd = dict(vr)
            mr = m_map.get(vd["ticker"])
            res = classify_resonance(vd, mr)
            if res["quadrant"] == "PRIME_RESONANCE":
                prime_res += 1
            if vd["action_signal"] in ("STRONG_BUY", "ACTIONABLE_BUY"):
                val_act += 1
            if mr and mr["trend_template_pass"] == 1 and mr["vcp_pass"] == 1:
                mm_ready += 1
            if vd["gate_status"] == "REJECTED_TRAP":
                rejected += 1
            if vd["gate_status"] == "SECTOR_ROUTED":
                routed += 1

        open_pos = conn.execute("SELECT COUNT(*) AS c FROM portfolio_positions WHERE is_open = 1").fetchone()["c"]
        unack_alerts = conn.execute("SELECT COUNT(*) AS c FROM exit_alerts WHERE acknowledged = 0").fetchone()["c"]
        rm = dict(conn.execute("SELECT * FROM risk_manager_state WHERE id = 1").fetchone())

        return {
            "as_of_date": target_dt,
            "available_dates": available_dates,
            "universe_count": len(v_rows),
            "prime_resonance_count": prime_res,
            "value_actionable_count": val_act,
            "mm_vcp_ready_count": mm_ready,
            "forensic_rejected_count": rejected,
            "sector_routed_count": routed,
            "open_positions_count": open_pos,
            "unacknowledged_alerts_count": unack_alerts,
            "risk_manager": {
                "account_equity": rm["account_equity"],
                "current_risk_tier": rm["current_risk_tier"],
                "risk_tier_pct": round(rm["current_risk_tier"] * 100.0, 2),
                "consecutive_wins": rm["consecutive_wins"],
                "consecutive_losses": rm["consecutive_losses"],
                "active_provider": rm["active_provider"],
            },
        }


@app.get("/api/screener")
def get_screener(
    mode: str = Query("resonance", pattern="^(resonance|value|mm)$"),
    preset: str = Query("COMPOSITE_ALPHA"),
    sector: str = Query("ALL"),
    as_of_date: str | None = None,
    only_forensic_pass: bool = False,
    only_actionable: bool = False,
    min_market_cap: float = 0.0,
    min_dollar_vol: float = 0.0,
) -> dict[str, Any]:
    with get_connection() as conn:
        target_dt = _ensure_date_scored(conn, as_of_date)

        rows = conn.execute(
            """
            SELECT
                s.ticker, s.company_name, s.exchange, s.gics_sector, s.gics_industry, s.is_cyclical, s.is_active,
                d.trade_date AS quote_date, d.close_price, d.market_cap, d.avg_daily_vol_30d_usd, d.beta_2y, d.momentum_6m,
                v.*,
                m.rs_rank, m.trend_template_pass, m.vcp_score_100, m.vcp_pass,
                m.pivot_price, m.last_low, m.buy_zone_low, m.buy_zone_high, m.stop_loss,
                m.stop_pct_at_pivot, m.recommended_shares, m.position_weight_pct,
                m.r2_target, m.gain_pct_to_2r, m.loose_base_warning, m.days_to_earnings
            FROM valuation_and_scores v
            JOIN securities s ON s.ticker = v.ticker
            LEFT JOIN daily_market_data d ON d.ticker = v.ticker AND d.trade_date = (
                SELECT MAX(trade_date) FROM daily_market_data d2 WHERE d2.ticker = v.ticker AND d2.trade_date <= ?
            )
            LEFT JOIN mm_signals m ON m.ticker = v.ticker AND m.as_of_date = v.as_of_date
            WHERE v.as_of_date = ?
            """,
            (target_dt, target_dt),
        ).fetchall()

        from app.market_policy import allowed_symbols
        allowed=allowed_symbols(conn,target_dt)
        enriched: list[dict[str, Any]] = []
        for raw in rows:
            r = dict(raw)
            r["is_cyclical"] = bool(r["is_cyclical"])
            r["is_active"] = bool(r["is_active"])
            r["gate_flags"] = json.loads(r.pop("gate_flags_json") or "[]")
            r.pop("piotroski_details_json", None)
            r["trend_template_pass"] = bool(r.get("trend_template_pass"))
            r["vcp_pass"] = bool(r.get("vcp_pass"))
            r["loose_base_warning"] = bool(r.get("loose_base_warning"))
            r["routed"] = r["gate_status"] == "SECTOR_ROUTED"
            r["price"] = r["close_price"]

            res = classify_resonance(r, r)
            r["quadrant"] = res["quadrant"]
            r["resonance_score"] = res["resonance_score"]

            if sector != "ALL" and r["gics_sector"] != sector:
                continue
            if (r.get("market_cap") or 0) < min_market_cap or (r.get("avg_daily_vol_30d_usd") or 0) < min_dollar_vol:
                continue
            if only_forensic_pass and r["gate_status"] not in ("PASS", "SECTOR_ROUTED"):
                continue
            if only_actionable:
                if r["gate_status"] not in ("PASS","SECTOR_ROUTED") or (allowed is not None and r["ticker"] not in allowed):continue
                if mode == "value" and r["action_signal"] not in ("STRONG_BUY", "ACTIONABLE_BUY"):
                    continue
                if mode == "mm" and not (r["trend_template_pass"] and r["vcp_pass"]):
                    continue
                if mode == "resonance" and r["quadrant"] != "PRIME_RESONANCE":
                    continue
            enriched.append(r)

        if mode == "value" and preset != "COMPOSITE_ALPHA":
            # Pull PIT TTM metrics needed by Magic Formula / Net-Net if preset filtering applies
            for item in enriched:
                pit = query_pit_financials(conn, item["ticker"], target_dt, period_types=("TTM", "FY"))
                if pit:
                    st = pit[0]
                    item["ebit"] = st.get("ebit")
                    item["cfo"] = st.get("cfo")
                    item["ca_minus_tl"] = (st.get("current_assets") or 0.0) - (st.get("total_liabilities") or 0.0)
                    ev = item.get("enterprise_value") or 1.0
                    item["earnings_yield"] = (st.get("ebit") or 0.0) / max(ev, 1.0)
                    nwc = max(0.0, (st.get("current_assets") or 0.0) - (st.get("current_liabilities") or 0.0))
                    item["roc_magic"] = (st.get("ebit") or 0.0) / max(1.0, nwc + (st.get("ppe_net") or 0.0))
                    item["magic_formula_score"] = (item["earnings_yield"] * 100.0) + (item["roc_magic"] * 50.0)
                    item["momentum_6m"] = item.get("momentum_6m") or 0.0
            filtered = filter_by_value_preset(enriched, preset)
            return {"as_of_date": target_dt, "count": len(filtered), "rows": filtered}

        if mode == "mm":
            enriched.sort(
                key=lambda x: (
                    1 if (x["trend_template_pass"] and x["vcp_pass"]) else 0,
                    x.get("vcp_score_100") or 0.0,
                    x.get("rs_rank") or 0,
                ),
                reverse=True,
            )
        elif mode == "value":
            enriched.sort(
                key=lambda x: (
                    1 if x["gate_status"] in ("PASS", "SECTOR_ROUTED") else 0,
                    x.get("total_score") or 0.0,
                ),
                reverse=True,
            )
        else:
            enriched.sort(
                key=lambda x: (
                    1 if x["quadrant"] == "PRIME_RESONANCE" else 0,
                    x.get("resonance_score") or 0.0,
                ),
                reverse=True,
            )

        return {"as_of_date": target_dt, "count": len(enriched), "rows": enriched}


@app.get("/api/stocks/{ticker}")
def get_stock_deep_dive(ticker: str, as_of_date: str | None = None) -> dict[str, Any]:
    t = ticker.upper().strip()
    with get_connection() as conn:
        sec_row = conn.execute("SELECT * FROM securities WHERE ticker = ?", (t,)).fetchone()
        if not sec_row:
            raise HTTPException(status_code=404, detail=f"Ticker {t} not found")
        target_dt = _ensure_date_scored(conn, as_of_date)

        val_row = conn.execute(
            "SELECT * FROM valuation_and_scores WHERE ticker = ? AND as_of_date = ?",
            (t, target_dt),
        ).fetchone()
        mm_row = conn.execute(
            "SELECT * FROM mm_signals WHERE ticker = ? AND as_of_date = ?",
            (t, target_dt),
        ).fetchone()

        if not val_row:
            raise HTTPException(status_code=404, detail=f"No valuation snapshot for {t} on {target_dt}")

        val_dict = dict(val_row)
        val_dict["gate_flags"] = json.loads(val_dict.pop("gate_flags_json") or "[]")
        val_dict["piotroski_details"] = json.loads(val_dict.pop("piotroski_details_json") or "{}")

        mm_dict = dict(mm_row) if mm_row else {}
        if mm_dict:
            mm_dict["trend_checks"] = json.loads(mm_dict.pop("trend_checks_json") or "{}")
            mm_dict["vcp_components"] = json.loads(mm_dict.pop("vcp_components_json") or "{}")
            mm_dict["swing_waves"] = json.loads(mm_dict.pop("swing_waves_json") or "[]")

        pit_fin = query_pit_financials(conn, t, target_dt, period_types=("TTM", "FY"))
        fy_only = [r for r in pit_fin if r["period_type"] == "FY"]
        curr_stmt = pit_fin[0] if pit_fin else None
        prev_stmt = fy_only[1] if len(fy_only) > 1 else (fy_only[0] if len(fy_only) == 1 and curr_stmt and curr_stmt["period_type"] == "TTM" else None)
        beneish = calc_beneish_m_score(curr_stmt, prev_stmt) if curr_stmt else {"m_score": None, "status": "NONE", "components": {}}

        bar_rows = conn.execute(
            """
            SELECT trade_date, open_price, high_price, low_price, close_price, adj_close, volume
            FROM daily_market_data
            WHERE ticker = ? AND trade_date <= ?
            ORDER BY trade_date ASC
            """,
            (t, target_dt),
        ).fetchall()
        df = pd.DataFrame([dict(r) for r in bar_rows])
        ind = compute_technical_indicators(df)
        ind_tail = ind.tail(252)
        price_history = []
        for _, row in ind_tail.iterrows():
            price_history.append({
                "trade_date": row["trade_date"],
                "open_price": round(float(row["open_price"]), 2),
                "high_price": round(float(row["high_price"]), 2),
                "low_price": round(float(row["low_price"]), 2),
                "close_price": round(float(row["close_price"]), 2),
                "adj_close": float(row["adj_close"]),
                "volume": int(row["volume"]),
                "sma50": round(float(row["sma50"]), 2) if pd.notna(row["sma50"]) else None,
                "sma150": round(float(row["sma150"]), 2) if pd.notna(row["sma150"]) else None,
                "sma200": round(float(row["sma200"]), 2) if pd.notna(row["sma200"]) else None,
                "ema21": round(float(row["ema21"]), 2) if pd.notna(row["ema21"]) else None,
            })

        rm = dict(conn.execute("SELECT * FROM risk_manager_state WHERE id = 1").fetchone())
        pivot = mm_dict.get("pivot_price") or float(df["high_price"].iloc[-1])
        last_low = mm_dict.get("last_low") or float(df["low_price"].iloc[-15:].min())
        atr14 = mm_dict.get("atr14") or max(0.5, pivot * 0.02)
        plan = compute_trade_plan(
            equity=float(rm["account_equity"]),
            pivot=float(pivot),
            last_low=float(last_low),
            atr14=float(atr14),
            risk_tier=float(rm["current_risk_tier"]),
        )

        res = classify_resonance(val_dict, mm_dict)
        sec_dict = dict(sec_row)
        gk = gatekeep_order(
            conn,
            ticker=t,
            sector=sec_dict["gics_sector"],
            entry_price=float(plan["entry_price"]),
            stop_loss=float(plan["stop_loss"]),
            requested_shares=int(plan["shares"]),
        )
        dossier = build_stock_research_dossier(
            security=sec_dict,
            valuation=val_dict,
            mm_signal=mm_dict,
            resonance=res,
            trade_plan=plan,
            gatekeep=gk,
        )

        return {
            "ticker": t,
            "as_of_date": target_dt,
            "security": sec_dict,
            "valuation": val_dict,
            "mm_signal": mm_dict,
            "resonance": res,
            "pit_financials": pit_fin,
            "price_history": price_history,
            "beneish_breakdown": beneish,
            "trade_plan": plan,
            "gatekeep": gk,
            "research": dossier,
        }


@app.post("/api/valuation/simulate")
def simulate_valuation(req: ValuationSimRequest) -> dict[str, Any]:
    t = req.ticker.upper().strip()
    with get_connection() as conn:
        target_dt = _ensure_date_scored(conn, req.as_of_date)
        val_row = conn.execute(
            "SELECT * FROM valuation_and_scores WHERE ticker = ? AND as_of_date = ?",
            (t, target_dt),
        ).fetchone()
        bar_row = conn.execute(
            """
            SELECT close_price, market_cap
            FROM daily_market_data
            WHERE ticker = ? AND trade_date <= ?
            ORDER BY trade_date DESC LIMIT 1
            """,
            (t, target_dt),
        ).fetchone()
        if not val_row or not bar_row:
            raise HTTPException(status_code=404, detail=f"Stock {t} not found")

        pit_fin = query_pit_financials(conn, t, target_dt, period_types=("TTM", "FY"))
        if not pit_fin:
            raise HTTPException(status_code=400, detail="No PIT financials available")
        stmt = pit_fin[0]
        shares = bar_row["market_cap"] / bar_row["close_price"] if bar_row["market_cap"] and bar_row["close_price"] else max(float(stmt.get("shares_diluted") or 1.0), 1.0)
        cyclical = conn.execute("SELECT is_cyclical FROM securities WHERE ticker=?", (t,)).fetchone()[0]
        oe_ps = dcf_cash_flow(stmt, [r for r in pit_fin if r["period_type"] == "FY"], cyclical, shares)
        net_cash_ps = float((stmt.get("cash_and_equiv") or 0.0) - (stmt.get("total_debt") or 0.0)) / shares
        cagr = float(val_row["fcf_cagr_5y"] if val_row["fcf_cagr_5y"] is not None else 0.05)
        g1 = max(-0.15, min(0.20, cagr))
        price = req.custom_price if req.custom_price is not None else float(bar_row["close_price"])

        iv_dcf = max(0.0, two_stage_dcf_per_share(max(oe_ps, 0.01), g1, req.hurdle_rate, req.terminal_g) + net_cash_ps) if oe_ps > 0 else float(val_row["iv_dcf"] or 0.0)
        iv_mult = float(val_row["iv_multiple"] or iv_dcf)
        iv_fcf = float(val_row["iv_fcf"] or iv_dcf)
        iv_base = round(0.45 * iv_dcf + 0.35 * iv_mult + 0.20 * iv_fcf, 2)
        buy_ceiling = round(iv_base * (1.0 - req.mos), 2)
        strong_buy = round(iv_base * (1.0 - min(0.65, req.mos + 0.10)), 2)
        implied_g = solve_reverse_dcf(price, oe_ps, net_cash_ps, req.hurdle_rate, req.terminal_g)

        return {
            "ticker": t,
            "price": round(price, 2),
            "iv_dcf": round(iv_dcf, 2),
            "iv_multiple": round(iv_mult, 2),
            "iv_fcf": round(iv_fcf, 2),
            "iv_base": iv_base,
            "buy_ceiling_price": buy_ceiling,
            "strong_buy_price": strong_buy,
            "trim_50_price": round(iv_base * 1.20, 2),
            "exit_full_price": round(iv_base * 1.35, 2),
            "price_to_iv_ratio": round(price / max(iv_base, 0.01), 3),
            "reverse_dcf_implied_g": implied_g,
            "fcf_cagr_5y": round(cagr, 4),
        }


@app.post("/api/mm/trade-plan")
def api_compute_trade_plan(req: TradePlanRequest) -> dict[str, Any]:
    return compute_trade_plan(
        equity=req.equity,
        pivot=req.pivot,
        last_low=req.last_low,
        atr14=req.atr14,
        risk_tier=req.risk_tier,
        theta_max=req.theta_max,
        c_max=req.c_max,
        w_max=req.w_max,
        entry_price=req.entry_price,
    )


@app.get("/api/portfolio")
def get_portfolio() -> dict[str, Any]:
    with get_connection() as conn:
        rm = dict(conn.execute("SELECT * FROM risk_manager_state WHERE id = 1").fetchone())
        latest_dt_row = conn.execute("SELECT MAX(trade_date) AS d FROM daily_market_data").fetchone()
        latest_dt = str(latest_dt_row["d"]) if latest_dt_row and latest_dt_row["d"] else "2026-12-09"

        pos_rows = conn.execute(
            """
            SELECT p.*, s.company_name, s.gics_sector
            FROM portfolio_positions p
            JOIN securities s ON s.ticker = p.ticker
            ORDER BY p.is_open DESC, p.position_id DESC
            """
        ).fetchall()

        positions = []
        total_mkt_val = 0.0
        for pr in pos_rows:
            d = dict(pr)
            t = d["ticker"]
            bar = conn.execute(
                "SELECT close_price FROM daily_market_data WHERE ticker = ? ORDER BY trade_date DESC LIMIT 1",
                (t,),
            ).fetchone()
            val = conn.execute(
                "SELECT iv_base, price_to_iv_ratio, piotroski_f_score, gate_status FROM valuation_and_scores WHERE ticker = ? ORDER BY as_of_date DESC LIMIT 1",
                (t,),
            ).fetchone()
            curr_px = float(bar["close_price"]) if bar else float(d["avg_cost_basis"])
            d["current_price"] = round(curr_px, 2)
            d["market_value"] = round(curr_px * float(d["shares_held"]), 2)
            if d["is_open"] == 1:
                total_mkt_val += d["market_value"]
            d["unrealized_pnl_pct"] = round(((curr_px / float(d["avg_cost_basis"])) - 1.0) * 100.0, 2)
            if d["initial_stop_loss"] and d["avg_cost_basis"] > d["initial_stop_loss"]:
                d["current_r_multiple"] = round((curr_px - d["avg_cost_basis"]) / (d["avg_cost_basis"] - d["initial_stop_loss"]), 2)
            else:
                d["current_r_multiple"] = None
            d["iv_base"] = val["iv_base"] if val else None
            d["price_to_iv_ratio"] = round(curr_px / val["iv_base"], 3) if (val and val["iv_base"]) else None
            d["piotroski_f_score"] = val["piotroski_f_score"] if val else None
            d["gate_status"] = val["gate_status"] if val else None
            positions.append(d)

        denom = max(float(rm["account_equity"]), total_mkt_val, 1.0)
        for d in positions:
            d["weight_pct"] = round((d["market_value"] / denom) * 100.0, 2) if d["is_open"] == 1 else 0.0

        alert_rows = conn.execute(
            """
            SELECT a.*, p.shares_held, p.avg_cost_basis, p.current_stop_loss
            FROM exit_alerts a
            JOIN portfolio_positions p ON p.position_id = a.position_id
            WHERE p.is_open = 1
            ORDER BY a.acknowledged ASC,
                     CASE a.severity WHEN 'CRITICAL' THEN 1 WHEN 'HIGH' THEN 2 WHEN 'MEDIUM' THEN 3 WHEN 'RISK_CAP' THEN 4 WHEN 'SCHEDULED' THEN 5 ELSE 6 END,
                     a.alert_id DESC
            """
        ).fetchall()
        alerts = []
        for ar in alert_rows:
            ad = dict(ar)
            ad["snapshot"] = json.loads(ad.pop("trigger_snapshot_json") or "{}")
            alerts.append(ad)

        return {
            "as_of_date": latest_dt,
            "risk_manager": {
                "account_equity": rm["account_equity"],
                "current_risk_tier": rm["current_risk_tier"],
                "risk_tier_pct": round(rm["current_risk_tier"] * 100.0, 2),
                "consecutive_wins": rm["consecutive_wins"],
                "consecutive_losses": rm["consecutive_losses"],
                "closed_trades": json.loads(rm["closed_trades_json"] or "[]"),
            },
            "positions": positions,
            "alerts": alerts,
        }


@app.post("/api/portfolio/positions")
def add_portfolio_position(req: NewPositionRequest) -> dict[str, Any]:
    t = req.ticker.upper().strip()
    with get_connection() as conn:
        sec = conn.execute("SELECT ticker FROM securities WHERE ticker = ?", (t,)).fetchone()
        if not sec:
            raise HTTPException(status_code=404, detail=f"Ticker {t} not found")
        entry_dt = req.entry_date
        if not entry_dt:
            row = conn.execute("SELECT MAX(trade_date) AS d FROM daily_market_data").fetchone()
            entry_dt = str(row["d"]) if row and row["d"] else datetime.utcnow().strftime("%Y-%m-%d")

        cur = conn.execute(
            """
            INSERT INTO portfolio_positions
            (ticker, engine_type, strategy_tag, entry_date, shares_initial, shares_held,
             avg_cost_basis, initial_stop_loss, current_stop_loss, free_roll_active, partial_sold_2r, target_weight_pct, is_open)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 0, 10.0, 1)
            """,
            (
                t,
                req.engine_type,
                req.strategy_tag,
                entry_dt,
                req.shares,
                req.shares,
                req.entry_price,
                req.stop_loss,
                req.stop_loss,
            ),
        )
        run_scoring_pipeline(conn)
        return {"position_id": cur.lastrowid, "ticker": t, "status": "created"}


@app.post("/api/portfolio/simulate-bar")
def simulate_position_bar(req: SimulateBarRequest) -> dict[str, Any]:
    with get_connection() as conn:
        pos_row = conn.execute(
            "SELECT * FROM portfolio_positions WHERE position_id = ?",
            (req.position_id,),
        ).fetchone()
        if not pos_row:
            raise HTTPException(status_code=404, detail="Position not found")
        pos = dict(pos_row)
        t = pos["ticker"]

        bar_rows = conn.execute(
            "SELECT * FROM daily_market_data WHERE ticker = ? ORDER BY trade_date ASC",
            (t,),
        ).fetchall()
        df = pd.DataFrame([dict(r) for r in bar_rows])
        ind = compute_technical_indicators(df)
        last = ind.iloc[-1]
        avg_vol50 = float(last["vol_sma50"]) if pd.notna(last["vol_sma50"]) else float(last["_vol"])
        ema21 = float(last["ema21"]) if pd.notna(last["ema21"]) else req.close
        sma50 = float(last["sma50"]) if pd.notna(last["sma50"]) else req.close
        sma200 = float(last["sma200"]) if pd.notna(last["sma200"]) else req.close

        init_stop = float(pos["initial_stop_loss"] or round(pos["avg_cost_basis"] * 0.93, 2))
        curr_stop = float(pos["current_stop_loss"] or init_stop)
        mm_pos = MMPosition(
            ticker=t,
            entry=float(pos["avg_cost_basis"]),
            initial_stop=init_stop,
            stop_loss=curr_stop,
            shares_initial=float(pos["shares_initial"]),
            shares_rem=float(pos["shares_held"]),
            days_held=3,
            free_roll_active=bool(pos["free_roll_active"]),
            partial_sold_2r=bool(pos["partial_sold_2r"]),
        )
        bar = DailyBar(
            open=req.open,
            high=max(req.high, req.open, req.close),
            low=min(req.low, req.open, req.close),
            close=req.close,
            volume=avg_vol50 * req.volume_mult,
            avg_vol50=avg_vol50,
            ema21=ema21,
            sma50=sma50,
            sma200=sma200,
            days_to_earnings=req.days_to_earnings,
        )
        signals = evaluate_exit_signals(mm_pos, bar)
        exec_res = apply_exit_orders(mm_pos, signals, bar)

        if req.apply:
            is_open = 0 if exec_res["closed"] else 1
            realized_r = None
            if exec_res["closed"]:
                risk_ps = max(0.01, mm_pos.entry - mm_pos.initial_stop)
                realized_r = round((req.close - mm_pos.entry) / risk_ps, 3)
                _update_risk_manager_db(conn, t, realized_r)

            conn.execute(
                """
                UPDATE portfolio_positions
                SET shares_held = ?, current_stop_loss = ?, free_roll_active = ?, partial_sold_2r = ?,
                    is_open = ?, closed_date = ?, close_reason = ?, realized_r_multiple = ?
                WHERE position_id = ?
                """,
                (
                    exec_res["shares_rem"],
                    exec_res["stop_loss"],
                    1 if mm_pos.free_roll_active else 0,
                    1 if mm_pos.partial_sold_2r else 0,
                    is_open,
                    datetime.utcnow().strftime("%Y-%m-%d") if exec_res["closed"] else None,
                    signals[-1]["action"] if (exec_res["closed"] and signals) else None,
                    realized_r,
                    req.position_id,
                ),
            )

        return {
            "ticker": t,
            "applied": req.apply,
            "signals": signals,
            "execution_preview": exec_res,
            "free_roll_active": mm_pos.free_roll_active,
            "partial_sold_2r": mm_pos.partial_sold_2r,
        }


def _update_risk_manager_db(conn, ticker: str, realized_r: float) -> float:
    rm_row = dict(conn.execute("SELECT * FROM risk_manager_state WHERE id = 1").fetchone())
    rm = ProgressiveRiskManager(
        risk_tier=float(rm_row["current_risk_tier"]),
        consecutive_wins=int(rm_row["consecutive_wins"]),
        consecutive_losses=int(rm_row["consecutive_losses"]),
    )
    new_tier = rm.record_closed_trade(realized_r)
    history = json.loads(rm_row["closed_trades_json"] or "[]")
    history.append({
        "ticker": ticker,
        "realized_r": realized_r,
        "closed_date": datetime.utcnow().strftime("%Y-%m-%d"),
        "risk_tier_after": new_tier,
    })
    conn.execute(
        """
        UPDATE risk_manager_state
        SET current_risk_tier = ?, consecutive_wins = ?, consecutive_losses = ?, closed_trades_json = ?
        WHERE id = 1
        """,
        (new_tier, rm.consecutive_wins, rm.consecutive_losses, json.dumps(history[-50:])),
    )
    return new_tier


@app.post("/api/portfolio/alerts/{alert_id}/action")
def act_on_exit_alert(alert_id: int, req: AlertActionRequest) -> dict[str, Any]:
    with get_connection() as conn:
        alert_row = conn.execute("SELECT * FROM exit_alerts WHERE alert_id = ?", (alert_id,)).fetchone()
        if not alert_row:
            raise HTTPException(status_code=404, detail="Alert not found")
        alert = dict(alert_row)
        pos_row = conn.execute(
            "SELECT * FROM portfolio_positions WHERE position_id = ?",
            (alert["position_id"],),
        ).fetchone()
        if not pos_row:
            raise HTTPException(status_code=404, detail="Position not found")
        pos = dict(pos_row)

        if req.action == "acknowledge":
            conn.execute("UPDATE exit_alerts SET acknowledged = 1 WHERE alert_id = ?", (alert_id,))
            return {"status": "acknowledged", "alert_id": alert_id, "reason": req.reason}

        # Execute action
        snap = json.loads(alert["trigger_snapshot_json"] or "{}")
        bar_row = conn.execute(
            "SELECT close_price FROM daily_market_data WHERE ticker = ? ORDER BY trade_date DESC LIMIT 1",
            (pos["ticker"],),
        ).fetchone()
        curr_px = float(bar_row["close_price"]) if bar_row else float(pos["avg_cost_basis"])
        sell_pct = float(alert["sell_pct"])
        shares_held = float(pos["shares_held"])
        new_stop = snap.get("new_stop_loss") or pos["current_stop_loss"]
        if pos["current_stop_loss"] is not None and new_stop is not None:
            new_stop = max(float(pos["current_stop_loss"]), float(new_stop))

        free_roll = 1 if (pos["free_roll_active"] == 1 or "MOVE_STOP_TO_BREAKEVEN" in alert["rule_code"]) else 0
        partial_2r = 1 if (pos["partial_sold_2r"] == 1 or "SELL_INTO_STRENGTH_PARTIAL" in alert["rule_code"]) else 0

        if sell_pct >= 1.0:
            new_shares = 0.0
            is_open = 0
            risk_ps = max(0.01, float(pos["avg_cost_basis"]) - float(pos["initial_stop_loss"] or pos["avg_cost_basis"] * 0.92))
            realized_r = round((curr_px - float(pos["avg_cost_basis"])) / risk_ps, 3)
            _update_risk_manager_db(conn, pos["ticker"], realized_r)
            conn.execute(
                """
                UPDATE portfolio_positions
                SET shares_held = 0, is_open = 0, closed_date = ?, close_reason = ?, realized_r_multiple = ?,
                    current_stop_loss = ?, free_roll_active = ?, partial_sold_2r = ?
                WHERE position_id = ?
                """,
                (
                    datetime.utcnow().strftime("%Y-%m-%d"),
                    alert["rule_code"],
                    realized_r,
                    new_stop,
                    free_roll,
                    partial_2r,
                    pos["position_id"],
                ),
            )
            conn.execute("UPDATE exit_alerts SET acknowledged = 1 WHERE position_id = ?", (pos["position_id"],))
        else:
            sold = math.floor(shares_held * sell_pct) if sell_pct > 0 else 0
            new_shares = max(0.0, shares_held - sold)
            is_open = 1 if new_shares > 0 else 0
            conn.execute(
                """
                UPDATE portfolio_positions
                SET shares_held = ?, is_open = ?, current_stop_loss = ?, free_roll_active = ?, partial_sold_2r = ?
                WHERE position_id = ?
                """,
                (new_shares, is_open, new_stop, free_roll, partial_2r, pos["position_id"]),
            )
            conn.execute("UPDATE exit_alerts SET acknowledged = 1 WHERE alert_id = ?", (alert_id,))

        return {
            "status": "executed",
            "alert_id": alert_id,
            "ticker": pos["ticker"],
            "rule_code": alert["rule_code"],
            "shares_remaining": new_shares,
            "new_stop_loss": new_stop,
        }


@app.post("/api/tickers/fetch")
def fetch_live_tickers(req: FetchTickersRequest) -> dict[str, Any]:
    clean_tickers = [t.upper().strip() for t in req.tickers if t.strip()][:10]
    if not clean_tickers:
        raise HTTPException(status_code=400, detail="Provide at least one US ticker symbol")

    with get_connection() as conn:
        rm = dict(conn.execute("SELECT active_provider, api_keys_json FROM risk_manager_state WHERE id = 1").fetchone())
        keys = json.loads(rm["api_keys_json"] or "{}")
        prov_name = rm["active_provider"]

        if prov_name == "fmp" and keys.get("fmp"):
            provider = FMPProvider(keys["fmp"])
        elif prov_name == "eodhd" and keys.get("eodhd"):
            provider = EODHDProvider(keys["eodhd"])
        elif prov_name == "polygon" and keys.get("polygon"):
            provider = PolygonProvider(keys["polygon"])
        else:
            provider = YFinanceProvider()

        results = []
        any_ok = False
        for sym in clean_tickers:
            res = provider.fetch_ticker(sym)
            if res.success and res.security and res.daily_bars:
                any_ok = True
                s = res.security
                conn.execute(
                    """
                    INSERT OR REPLACE INTO securities
                    (ticker, company_name, exchange, currency, gics_sector, gics_industry, is_cyclical, is_active, delisted_date)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        s["ticker"],
                        s["company_name"],
                        s["exchange"],
                        s["currency"],
                        s["gics_sector"],
                        s["gics_industry"],
                        s["is_cyclical"],
                        s["is_active"],
                        s["delisted_date"],
                    ),
                )
                for fr in res.financials_pit:
                    cols = list(fr.keys())
                    placeholders = ",".join("?" for _ in cols)
                    conn.execute(
                        f"INSERT OR REPLACE INTO financial_statements_pit ({','.join(cols)}) VALUES ({placeholders})",
                        [fr[c] for c in cols],
                    )
                for b in res.daily_bars:
                    conn.execute(
                        """
                        INSERT OR REPLACE INTO daily_market_data
                        (ticker, trade_date, open_price, high_price, low_price, close_price, adj_close,
                         volume, market_cap, avg_daily_vol_30d_usd, sma_200, momentum_6m, momentum_6m_pct_rank, beta_2y, days_to_earnings)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            b["ticker"],
                            b["trade_date"],
                            b["open_price"],
                            b["high_price"],
                            b["low_price"],
                            b["close_price"],
                            b["adj_close"],
                            b["volume"],
                            b["market_cap"],
                            b["avg_daily_vol_30d_usd"],
                            b["sma_200"],
                            b["momentum_6m"],
                            b["momentum_6m_pct_rank"],
                            b["beta_2y"],
                            b["days_to_earnings"],
                        ),
                    )
            results.append({"ticker": sym, "success": res.success, "source": res.source, "message": res.message})

        if any_ok:
            pipeline_res = run_scoring_pipeline(conn)
        else:
            pipeline_res = {}

        return {"results": results, "pipeline": pipeline_res}


@app.get("/api/settings/provider")
def get_provider_settings() -> dict[str, Any]:
    with get_connection() as conn:
        rm = dict(conn.execute("SELECT * FROM risk_manager_state WHERE id = 1").fetchone())
        keys = json.loads(rm["api_keys_json"] or "{}")
        masked = {k: ("••••" + v[-4:] if len(v) > 4 else "set") for k, v in keys.items() if v}
        return {
            "active_provider": rm["active_provider"],
            "account_equity": rm["account_equity"],
            "configured_keys": masked,
        }


@app.post("/api/settings/provider")
def save_provider_settings(req: ProviderSettingsRequest) -> dict[str, Any]:
    with get_connection() as conn:
        rm = dict(conn.execute("SELECT * FROM risk_manager_state WHERE id = 1").fetchone())
        keys = json.loads(rm["api_keys_json"] or "{}")
        if req.api_keys:
            for k, v in req.api_keys.items():
                if v.strip():
                    keys[k] = v.strip()
        eq = req.account_equity if req.account_equity and req.account_equity > 0 else float(rm["account_equity"])
        conn.execute(
            "UPDATE risk_manager_state SET active_provider = ?, account_equity = ?, api_keys_json = ? WHERE id = 1",
            (req.active_provider, eq, json.dumps(keys)),
        )
        run_scoring_pipeline(conn)
        return {"status": "saved", "active_provider": req.active_provider, "account_equity": eq}


@app.post("/api/backtest/run")
def run_backtest_endpoint(req: BacktestRequest) -> dict[str, Any]:
    observations = _recent_observations(req.lookback_days)
    if observations:
        aliases={"RESONANCE":"RESONANCE","MM_PROGRESSIVE":"MM_VCP","MM_FIXED_1PCT":"MM_FIXED_1PCT","VALUE_COMPOSITE":"VALUE"}
        strategies={}
        for key,mode in aliases.items():
            paper=replay(observations,mode,cost_bps=req.slippage_bps)
            strategies[key]={**paper,"equity_curve":[{"date":d,"equity":v} for d,v in paper["curve_pts"]],
                             "delisted_tickers_included":[],"trade_count":paper["closed_count"]}
        return {"strategies":strategies,"expectancy_matrices":compute_expectancy_matrices(),
                "markov_monte_carlo":run_markov_monte_carlo(n_paths=req.n_monte_carlo,n_trades=120,seed=42)}
    with get_connection() as conn:
        bt = WalkForwardBacktester(conn)
        strategies = {
            "RESONANCE": bt.run(mode="RESONANCE", use_progressive_risk=True, slippage_bps=req.slippage_bps, lookback_days=req.lookback_days),
            "MM_PROGRESSIVE": bt.run(mode="MM_PROGRESSIVE", use_progressive_risk=True, slippage_bps=req.slippage_bps, lookback_days=req.lookback_days),
            "MM_FIXED_1PCT": bt.run(mode="MM_FIXED_1PCT", use_progressive_risk=False, slippage_bps=req.slippage_bps, lookback_days=req.lookback_days),
            "VALUE_COMPOSITE": bt.run(mode="VALUE_COMPOSITE", use_progressive_risk=False, slippage_bps=req.slippage_bps, lookback_days=req.lookback_days),
        }
        return {
            "strategies": strategies,
            "expectancy_matrices": compute_expectancy_matrices(),
            "markov_monte_carlo": run_markov_monte_carlo(n_paths=req.n_monte_carlo, n_trades=120, seed=42),
        }


class ScanRunRequest(BaseModel):
    scope: str = "US_FULL_MARKET"
    batch_limit: int = Field(60, ge=5, le=90)
    live_network: bool = True


class ScanScheduleRequest(BaseModel):
    enabled: bool = True
    frequency_mode: str = Field("DAILY_CLOSE", pattern="^(DAILY_CLOSE|TWICE_DAILY|EVERY_6H)$")
    preferred_utc_hour: int = Field(21, ge=0, le=23)
    preferred_utc_minute: int = Field(30, ge=0, le=59)


class RiskPolicyRequest(BaseModel):
    max_portfolio_heat_pct: float = Field(6.0, ge=1.0, le=20.0)
    max_single_position_pct: float = Field(20.0, ge=5.0, le=50.0)
    max_sector_exposure_pct: float = Field(35.0, ge=10.0, le=80.0)
    drawdown_halt_pct: float = Field(8.0, ge=2.0, le=25.0)
    regime_override: str | None = None


class GatekeepRequest(BaseModel):
    ticker: str
    sector: str
    entry_price: float = Field(..., gt=0)
    stop_loss: float = Field(..., gt=0)
    requested_shares: int | None = None


@app.get("/api/scanner/status")
def api_scanner_status(live_regime: bool = False) -> dict[str, Any]:
    with get_connection() as conn:
        return get_scanner_status(conn, live_regime=live_regime)


@app.post("/api/scanner/run")
def api_scanner_run(req: ScanRunRequest) -> dict[str, Any]:
    with _scan_lock:
        with get_connection() as conn:
            scan = run_full_market_scan(conn, trigger_type="MANUAL_SWEEP", scope=req.scope,
                                        batch_limit=req.batch_limit, live_network=req.live_network)
        if req.live_network:
            _publish_backend_scan(scan)
        return scan


@app.post("/api/scanner/schedule")
def api_scanner_schedule(req: ScanScheduleRequest) -> dict[str, Any]:
    with get_connection() as conn:
        conn.execute(
            """
            UPDATE scan_schedule_config
            SET enabled = ?, frequency_mode = ?, preferred_utc_hour = ?, preferred_utc_minute = ?
            WHERE id = 1
            """,
            (1 if req.enabled else 0, req.frequency_mode, req.preferred_utc_hour, req.preferred_utc_minute),
        )
        return get_scanner_status(conn, live_regime=False)


@app.get("/api/risk/dashboard")
def api_risk_dashboard(live_regime: bool = False) -> dict[str, Any]:
    with get_connection() as conn:
        return compute_risk_dashboard(conn, live_regime=live_regime)


@app.post("/api/risk/policy")
def api_risk_policy(req: RiskPolicyRequest) -> dict[str, Any]:
    override_val = req.regime_override
    if override_val in ("VOLATILE_CAUTION", "BEAR_LOCKDOWN"):
        override_val = "BEAR_DEFENSIVE"
    elif override_val not in ("BULL_CONFIRMED", "BEAR_DEFENSIVE"):
        override_val = None
    with get_connection() as conn:
        conn.execute(
            """
            UPDATE risk_control_policy
            SET max_portfolio_heat_pct = ?, max_single_position_pct = ?, max_sector_exposure_pct = ?,
                drawdown_halt_pct = ?, drawdown_halve_pct = ?, regime_override = ?
            WHERE id = 1
            """,
            (
                req.max_portfolio_heat_pct,
                req.max_single_position_pct,
                req.max_sector_exposure_pct,
                req.drawdown_halt_pct,
                round(req.drawdown_halt_pct * 0.625, 2),
                override_val,
            ),
        )
        return compute_risk_dashboard(conn, live_regime=False)


@app.post("/api/risk/gatekeep")
def api_risk_gatekeep(req: GatekeepRequest) -> dict[str, Any]:
    with get_connection() as conn:
        return gatekeep_order(
            conn,
            ticker=req.ticker,
            sector=req.sector,
            entry_price=req.entry_price,
            stop_loss=req.stop_loss,
            requested_shares=req.requested_shares,
        )


@app.post("/api/risk/auto-derisk")
def api_risk_auto_derisk() -> dict[str, Any]:
    with get_connection() as conn:
        return execute_auto_derisk(conn)


class UpdatePositionRequest(BaseModel):
    shares_held: float = Field(..., gt=0)
    avg_cost_basis: float = Field(..., gt=0)
    current_stop_loss: float | None = None
    strategy_tag: str | None = None


class SystemRebalanceRequest(BaseModel):
    strategy_mode: str = Field("RESONANCE", pattern="^(RESONANCE|VALUE|MM_VCP)$")
    lookback_days: int = Field(75, ge=25, le=180)
    initial_capital: float = Field(100000.0, ge=5000.0, le=10000000.0)


class StockMemoRequest(BaseModel):
    ticker: str
    as_of_date: str | None = None


@app.put("/api/portfolio/positions/{position_id}")
def update_portfolio_position(position_id: int, req: UpdatePositionRequest) -> dict[str, Any]:
    with get_connection() as conn:
        row = conn.execute(
            "SELECT * FROM portfolio_positions WHERE position_id = ?", (position_id,)
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Position not found")
        stop = req.current_stop_loss if req.current_stop_loss is not None else row["current_stop_loss"]
        tag = req.strategy_tag or row["strategy_tag"]
        conn.execute(
            """
            UPDATE portfolio_positions
            SET shares_held = ?, avg_cost_basis = ?, current_stop_loss = ?, strategy_tag = ?
            WHERE position_id = ?
            """,
            (req.shares_held, req.avg_cost_basis, stop, tag, position_id),
        )
        run_scoring_pipeline(conn)
        return {"status": "updated", "position_id": position_id}


@app.delete("/api/portfolio/positions/{position_id}")
def delete_portfolio_position(position_id: int) -> dict[str, Any]:
    with get_connection() as conn:
        row = conn.execute(
            "SELECT * FROM portfolio_positions WHERE position_id = ?", (position_id,)
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Position not found")
        conn.execute("DELETE FROM exit_alerts WHERE position_id = ?", (position_id,))
        conn.execute("DELETE FROM portfolio_positions WHERE position_id = ?", (position_id,))
        return {"status": "deleted", "position_id": position_id, "ticker": row["ticker"]}


@app.get("/api/system-portfolio")
def api_get_system_portfolio() -> dict[str, Any]:
    observations=_recent_observations(65)
    if observations:
        return replay(observations,"RESONANCE")
    with get_connection() as conn:
        return get_system_portfolio(conn)


@app.post("/api/system-portfolio/rebalance")
def api_rebalance_system_portfolio(req: SystemRebalanceRequest) -> dict[str, Any]:
    observations=_recent_observations(req.lookback_days)
    if observations:
        return replay(observations,req.strategy_mode,capital=req.initial_capital)
    with get_connection() as conn:
        return run_system_portfolio_simulation(
            conn,
            strategy_mode=req.strategy_mode,
            initial_capital=req.initial_capital,
            lookback_days=req.lookback_days,
            persist=True,
        )


@app.post("/api/ai/stock-memo")
def api_ai_stock_memo(req: StockMemoRequest) -> dict[str, Any]:
    dd = get_stock_deep_dive(req.ticker, as_of_date=req.as_of_date)
    with get_connection() as conn:
        rk = compute_risk_dashboard(conn, live_regime=False)
    return generate_stock_ai_memo(
        security=dd["security"],
        valuation=dd["valuation"],
        mm_signal=dd["mm_signal"],
        resonance=dd["resonance"],
        dossier=dd["research"],
        risk_summary=rk,
    )


@app.get("/api/macro/overview")
def api_macro_overview(live_network: bool = True) -> dict[str, Any]:
    breadth: dict[str, Any] | None = None
    with get_connection() as conn:
        latest_run = conn.execute(
            "SELECT regime_snapshot_json FROM market_scan_runs ORDER BY scan_id DESC LIMIT 1"
        ).fetchone()
        if latest_run and latest_run["regime_snapshot_json"]:
            snap = json.loads(latest_run["regime_snapshot_json"])
            audit = snap.get("full_market_audit") or {}
            if audit.get("breadth"):
                breadth = {
                    **audit["breadth"],
                    "total_evaluated": audit.get("tickers_actually_evaluated") or audit.get("total_exchange_equities"),
                    "coverage_pct": audit.get("coverage_pct"),
                }
    return fetch_global_macro_overview(live_network=live_network, breadth_override=breadth)


class MacroBriefRequest(BaseModel):
    live_network: bool = False


@app.post("/api/ai/macro-brief")
def api_ai_macro_brief(
    live_network: bool = False,
    body: MacroBriefRequest | None = None,
) -> dict[str, Any]:
    use_live = body.live_network if body is not None else live_network
    macro_data = api_macro_overview(live_network=use_live)
    return generate_macro_ai_brief(macro_data)


@app.get("/", include_in_schema=False)
def serve_pwa_index():
    idx = _published_dir() / "index.html"
    if not idx.exists():
        idx = STATIC_DIR / "index.html"
    if not idx.exists():
        raise HTTPException(status_code=404, detail="PWA index not built")
    return FileResponse(idx, media_type="text/html; charset=utf-8")


@app.get("/scan-index.json", include_in_schema=False)
def serve_scan_index():
    path = _published_dir()/"scan-index.json"
    if not path.is_file():
        raise HTTPException(status_code=404,detail="No live market observation published")
    return FileResponse(path,media_type="application/json")


@app.get("/history/{asset:path}", include_in_schema=False)
def serve_market_history(asset: str):
    root=(_published_dir()/"history").resolve()
    path=(root/asset).resolve()
    if not path.is_relative_to(root) or not path.is_file():
        raise HTTPException(status_code=404,detail="No archived observation")
    return FileResponse(path)


@app.get("/research/prior-momentum-ledger.csv",include_in_schema=False)
def serve_legacy_reconciliation():
    return FileResponse(STATIC_DIR/"research"/"prior-momentum-ledger.csv",media_type="text/csv")


@app.get("/manifest.json", include_in_schema=False)
def serve_pwa_manifest():
    return FileResponse(STATIC_DIR / "manifest.json", media_type="application/manifest+json")


@app.get("/icon.svg", include_in_schema=False)
def serve_pwa_icon():
    return FileResponse(STATIC_DIR / "icon.svg", media_type="image/svg+xml")


@app.get("/apple-touch-icon.png", include_in_schema=False)
def serve_pwa_apple_icon():
    return FileResponse(STATIC_DIR / "apple-touch-icon.png", media_type="image/png")


@app.get("/icon-192.png", include_in_schema=False)
def serve_pwa_icon_192():
    return FileResponse(STATIC_DIR / "icon-192.png", media_type="image/png")


@app.get("/icon-512.png", include_in_schema=False)
def serve_pwa_icon_512():
    return FileResponse(STATIC_DIR / "icon-512.png", media_type="image/png")


@app.get("/sw.js", include_in_schema=False)
def serve_pwa_sw():
    return FileResponse(STATIC_DIR / "sw.js", media_type="application/javascript")




