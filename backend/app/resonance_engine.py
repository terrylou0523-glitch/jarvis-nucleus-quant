from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from typing import Any

import numpy as np
import pandas as pd

from app.market_policy import peer_group, historical_multiples, peer_sample
from app.db import query_pit_financials
from app.mm_core import (
    DailyBar,
    MMPosition,
    compute_technical_indicators,
    compute_trade_plan,
    compute_universe_rs_ranks,
    evaluate_exit_signals,
    evaluate_trend_template,
    evaluate_vcp_ensemble,
)
from app.value_core import evaluate_value_exits, score_universe_value


def classify_resonance(val_row: dict[str, Any], mm_row: dict[str, Any] | None) -> dict[str, Any]:
    """
    Combine Value Valuation/Forensic Score and MM Tier 1 Signal into Dual-Engine Resonance Quadrant.
    """
    gate = val_row.get("gate_status", "PASS")
    val_total = float(val_row.get("total_score") or 0.0)
    f_score = int(val_row.get("piotroski_f_score") or 0)
    p_iv = val_row.get("price_to_iv_ratio")
    action_sig = val_row.get("action_signal", "HOLD_MONITOR")

    rs_rank = int(mm_row["rs_rank"]) if (mm_row and mm_row.get("rs_rank") is not None) else 0
    trend_pass = bool(mm_row and mm_row.get("trend_template_pass"))
    vcp_score = float(mm_row["vcp_score_100"]) if (mm_row and mm_row.get("vcp_score_100") is not None) else 0.0
    vcp_pass = bool(mm_row and mm_row.get("vcp_pass"))

    if gate == "DATA_PENDING":
        return {"quadrant":"DATA_PENDING","resonance_score":0.0}
    if gate == "REJECTED_TRAP":
        quadrant = "FORENSIC_VETO"
        res_score = 0.0
    elif gate == "EXCLUDED_LIQUIDITY":
        quadrant = "EXCLUDED_LIQUIDITY"
        res_score = 0.0
    elif (
        gate in ("PASS", "SECTOR_ROUTED")
        and f_score >= 6
        and (p_iv is not None and p_iv <= 1.10)
        and trend_pass
        and vcp_pass
    ):
        quadrant = "PRIME_RESONANCE"
        res_score = round(0.50 * val_total + 0.25 * rs_rank + 0.25 * vcp_score, 2)
    elif action_sig in ("STRONG_BUY", "ACTIONABLE_BUY"):
        quadrant = "VALUE_BUY_ZONE"
        res_score = round(0.50 * val_total + 0.25 * rs_rank + 0.25 * vcp_score, 2)
    elif trend_pass and vcp_pass:
        quadrant = "MOMENTUM_VCP_READY"
        res_score = round(0.50 * val_total + 0.25 * rs_rank + 0.25 * vcp_score, 2)
    else:
        quadrant = "WAIT_OR_HOLD"
        res_score = round(0.50 * val_total + 0.25 * rs_rank + 0.25 * vcp_score, 2)

    return {
        "quadrant": quadrant,
        "resonance_score": res_score,
    }


def run_scoring_pipeline(
    conn: sqlite3.Connection,
    as_of_date: str | None = None,
    min_market_cap: float = 200_000_000.0,
    min_avg_vol_usd: float = 1_000_000.0,
    universe: set[str] | None = None,
    reference: dict | None = None, latest_periods: dict | None = None,
) -> dict[str, Any]:
    """
    Execute complete Point-in-Time Dual-Engine scoring pipeline for a given `as_of_date`
    (defaults to latest trade_date in `daily_market_data`), persisting results into
    `valuation_and_scores`, `mm_signals`, and updating `exit_alerts` for open positions.
    """
    if as_of_date is None:
        row = conn.execute("SELECT MAX(trade_date) AS max_dt FROM daily_market_data").fetchone()
        if not row or not row["max_dt"]:
            return {"as_of_date": None, "scored_count": 0}
        as_of_date = str(row["max_dt"])

    sec_rows = conn.execute("SELECT * FROM securities ORDER BY ticker").fetchall()
    securities = {r["ticker"]: dict(r) for r in sec_rows}

    # Eligible securities as of `as_of_date` (exclude tickers already delisted prior to as_of_date)
    active_tickers = [
        t
        for t, s in securities.items()
        if (universe is None or t in universe) and (s["is_active"] == 1 or (s["delisted_date"] and s["delisted_date"] >= as_of_date))
    ]

    # Load daily OHLCV up to as_of_date
    bars_by_ticker: dict[str, pd.DataFrame] = {}
    close_series_map: dict[str, pd.Series] = {}

    for t in active_tickers:
        rows = conn.execute(
            """
            SELECT *
            FROM daily_market_data
            WHERE ticker = ? AND trade_date <= ?
            ORDER BY trade_date ASC
            """,
            (t, as_of_date),
        ).fetchall()
        if not rows:
            continue
        df = pd.DataFrame([dict(r) for r in rows])
        df["trade_date"] = pd.to_datetime(df["trade_date"])
        df = df.set_index("trade_date").sort_index()
        bars_by_ticker[t] = df
        close_series_map[t] = df["adj_close"].astype(float)

    if not bars_by_ticker:
        return {"as_of_date": as_of_date, "scored_count": 0}

    close_panel = pd.DataFrame(close_series_map).sort_index()
    for t in bars_by_ticker:
        sec = securities[t]
        if sec["is_active"] == 1:
            close_panel[t] = close_panel[t].ffill(limit=3)
    rs_res = compute_universe_rs_ranks(close_panel)
    rs_raw_df = rs_res["rs_raw"].replace([np.inf, -np.inf], np.nan)
    rs_rank_df = rs_res["rs_rank"].where(rs_raw_df.notna())

    latest_dt = pd.to_datetime(as_of_date)
    if latest_dt not in close_panel.index:
        latest_dt = close_panel.index[-1]
        as_of_date = latest_dt.strftime("%Y-%m-%d")

    # Compute 6-month momentum cross-sectional rank
    mom6_map: dict[str, float] = {}
    for t, df in bars_by_ticker.items():
        first = float(df["adj_close"].iloc[-min(len(df), 127)])
        last = float(df["adj_close"].iloc[-1])
        if np.isfinite(first) and np.isfinite(last) and first > 0 and last > 0:
            m = last / first - 1.0
            if np.isfinite(m):
                mom6_map[t] = m
    mom_vals = sorted(mom6_map.items(), key=lambda x: x[1])
    n_m = len(mom_vals)
    mom_rank_map = {
        t: (round((idx / (n_m - 1)) * 100.0, 2) if n_m > 1 else 50.0)
        for idx, (t, _) in enumerate(mom_vals)
    }

    if reference is not None:
        from bisect import bisect_left
        reference.setdefault("ranking_members",sorted(bars_by_ticker))
        locked=reference.setdefault("mom6",sorted(mom6_map.values()))
        for t,v in mom6_map.items():
            mom_rank_map[t]=round(100*min(1,bisect_left(locked,v)/max(1,len(locked)-1)),2)
        locked_rs=reference.setdefault("rs",sorted(rs_raw_df.loc[latest_dt].dropna().tolist()))
        for t,v in rs_raw_df.loc[latest_dt].dropna().items():
            rs_rank_df.loc[latest_dt,t]=round(1+98*min(1,bisect_left(locked_rs,v)/max(1,len(locked_rs)-1)))
    # Prepare Value engine inputs strictly obeying PIT `available_date <= as_of_date`
    value_inputs: list[dict[str, Any]] = []
    sector_ev_ebit_buckets: dict[str, list[float]] = {}
    sector_p_ffo_buckets: dict[str, list[float]] = {}

    pit_cache: dict[str, dict[str, Any]] = {}
    for t, df in bars_by_ticker.items():
        sec = securities[t]
        # Restore missing SQL values before downstream comparisons and peer sampling.
        last_bar = {key: None if pd.isna(v) or (isinstance(v, float) and not np.isfinite(v)) else v
                    for key,v in df.iloc[-1].to_dict().items()}
        last_bar["momentum_6m"] = mom6_map.get(t)
        last_bar["momentum_6m_pct_rank"] = mom_rank_map.get(t)
        sma200_series = df["adj_close"].rolling(min(200, len(df))).mean()
        last_bar["sma_200"] = float(sma200_series.iloc[-1])

        pit_ttm_list = query_pit_financials(conn, t, as_of_date, period_types=("TTM",))
        pit_fy_list = query_pit_financials(conn, t, as_of_date, period_types=("FY",))
        pit_ttm = max(pit_ttm_list[:1] + pit_fy_list[:1], key=lambda row: row["period_end_date"], default=None)

        pit_cache[t] = {
            "security": sec,
            "market_bar": last_bar,
            "pit_ttm": pit_ttm,
            "pit_fy_history": pit_fy_list,
        }
        if pit_ttm and (last_bar.get("market_cap") or 0) >= min_market_cap:
            ebit = pit_ttm.get("ebit") or 0.0
            ev = float(last_bar["market_cap"]) + (pit_ttm.get("total_debt") or 0.0) - (pit_ttm.get("cash_and_equiv") or 0.0)
            if ebit > 0 and ev > 0:
                sector_ev_ebit_buckets.setdefault(sec["gics_sector"], []).append(ev / ebit)
            if sec["gics_sector"] == "Real Estate":
                ffo = pit_ttm.get("ffo") or ((pit_ttm.get("net_income") or 0.0) + (pit_ttm.get("depreciation_amort") or 0.0))
                if ffo > 0:
                    sector_p_ffo_buckets.setdefault("Real Estate", []).append(float(last_bar["market_cap"]) / ffo)

    sector_medians = {
        s: float(np.median(vals)) for s, vals in sector_ev_ebit_buckets.items() if vals
    }
    reit_peer_p_ffo = float(np.median(sector_p_ffo_buckets.get("Real Estate", [15.0])))

    for t, payload in pit_cache.items():
        sec = payload["security"]
        payload["peer_median_ev_ebit"] = sector_medians.get(sec["gics_sector"], 13.5)
        payload["peer_median_p_ffo"] = reit_peer_p_ffo
        if reference is not None:
            group = peer_group(sec)
            peers = peer_sample(reference,sec)
            payload["peer_median_ev_ebit"]=peers.get("median")
            payload["peer_median_p_ffo"]=peers.get("median") or 15.
        share_records=[]
        multiples,yields=historical_multiples(bars_by_ticker[t],payload["pit_fy_history"],share_records)
        payload["multiple_samples"]=len(multiples)
        payload["yield_samples"]=len(yields)
        if multiples:
            payload["hist_5y_ev_ebit"]=float(np.median(multiples))
        if yields:
            payload["hist_5y_fcf_yield"]=float(np.median(yields))
        if reference is not None:
            reference.setdefault("samples",{})[t]=dict(group=group,excluded_self=True,peers=peers.get("count",0),historical=len(multiples),share_evidence=share_records,
                median=peers.get("median"),historical_multiple=payload.get("hist_5y_ev_ebit"))
        value_inputs.append(payload)

    val_results = score_universe_value(
        value_inputs,
        min_market_cap=min_market_cap,
        min_avg_vol_usd=min_avg_vol_usd,
        rank_reference=reference.setdefault("factors",{}) if reference is not None else None,
    )
    if reference is not None:
        for r in val_results:
            t = r["ticker"]
            stmt=pit_cache[t]["pit_ttm"]
            if not stmt:continue
            available=(latest_periods or {}).get(t)
            end=datetime.fromisoformat(stmt["period_end_date"])
            reasons=[]
            if not stmt["filing_date"]: reasons.append("UNVERIFIED_FILING_DATE")
            if available and (datetime.fromisoformat(available)-end).days>7: reasons.append("NEWER_FILING")
            if (datetime.fromisoformat(as_of_date)-end).days>195: reasons.append("AGING_FINANCIALS")
            if reasons:
                r.update(gate_status="DATA_PENDING",action_signal="HOLD_MONITOR")
                r["gate_flags"]=reasons+r["gate_flags"]
    supports_pending="DATA_PENDING" in conn.execute("SELECT sql FROM sqlite_master WHERE name='valuation_and_scores'").fetchone()[0]
    val_by_ticker = {r["ticker"]: r for r in val_results}

    # Read current Risk Manager state for MM Trade Plan sizing
    rm_row = conn.execute("SELECT * FROM risk_manager_state WHERE id = 1").fetchone()
    equity = float(rm_row["account_equity"]) if rm_row else 100_000.0
    risk_tier = float(rm_row["current_risk_tier"]) if rm_row else 0.01

    # Persist Value & MM results
    mm_by_ticker: dict[str, dict[str, Any]] = {}
    for t, df in bars_by_ticker.items():
        rs_raw_val = None
        rs_rank_val = None
        if latest_dt in rs_rank_df.index and t in rs_rank_df.columns:
            raw_v = rs_raw_df.loc[latest_dt, t]
            rk_v = rs_rank_df.loc[latest_dt, t]
            if pd.notna(raw_v):
                rs_raw_val = round(float(raw_v), 4)
            if pd.notna(rk_v):
                rs_rank_val = int(rk_v)

        trend = evaluate_trend_template(df, rs_rank_val, strict_3b=False, strict_6b=False)
        vcp = evaluate_vcp_ensemble(df, order=4)

        pivot = vcp.get("pivot_price") or float(df["high_price"].iloc[-1])
        last_low = vcp.get("last_low") or float(df["low_price"].iloc[-15:].min())
        ind_df = compute_technical_indicators(df)
        atr14 = float(ind_df["atr14"].iloc[-1]) if pd.notna(ind_df["atr14"].iloc[-1]) else max(0.5, pivot * 0.02)
        avg_vol50 = float(ind_df["vol_sma50"].iloc[-1]) if pd.notna(ind_df["vol_sma50"].iloc[-1]) else float(df["volume"].mean())
        days_to_earn = df["days_to_earnings"].iloc[-1]
        days_to_earn = int(days_to_earn) if pd.notna(days_to_earn) else None

        plan = compute_trade_plan(
            equity=equity,
            pivot=pivot,
            last_low=last_low,
            atr14=atr14,
            risk_tier=risk_tier,
        )

        mm_record = {
            "ticker": t,
            "as_of_date": as_of_date,
            "rs_raw": rs_raw_val,
            "rs_rank": rs_rank_val,
            "trend_template_pass": 1 if trend["trend_template_pass"] else 0,
            "trend_checks": trend["checks"],
            "vcp_score_100": vcp["vcp_score_100"],
            "vcp_pass": 1 if vcp["vcp_pass"] else 0,
            "vcp_components": vcp["components"],
            "swing_waves": vcp["swing_waves"],
            "pivot_price": plan["pivot"],
            "last_low": plan["last_low"],
            "atr14": round(atr14, 4),
            "avg_vol50": round(avg_vol50, 2),
            "loose_base_warning": 1 if plan["loose_base_warning"] else 0,
            "buy_zone_low": plan["buy_zone_low"],
            "buy_zone_high": plan["buy_zone_high"],
            "stop_loss": plan["stop_loss"],
            "stop_pct_at_pivot": plan["pivot_stop_pct"],
            "recommended_shares": plan["shares"],
            "position_weight_pct": plan["position_weight_pct"],
            "r1_breakeven": plan["r1_breakeven"],
            "r2_target": plan["r2_target"],
            "r3_target": plan["r3_target"],
            "gain_pct_to_2r": plan["gain_pct_to_2r"],
            "days_to_earnings": days_to_earn,
        }
        mm_by_ticker[t] = mm_record

        conn.execute(
            """
            INSERT OR REPLACE INTO mm_signals (
                ticker, as_of_date, rs_raw, rs_rank, trend_template_pass, trend_checks_json,
                vcp_score_100, vcp_pass, vcp_components_json, swing_waves_json,
                pivot_price, last_low, atr14, avg_vol50, loose_base_warning,
                buy_zone_low, buy_zone_high, stop_loss, stop_pct_at_pivot,
                recommended_shares, position_weight_pct, r1_breakeven, r2_target, r3_target,
                gain_pct_to_2r, days_to_earnings
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                t,
                as_of_date,
                rs_raw_val,
                rs_rank_val,
                mm_record["trend_template_pass"],
                json.dumps(trend["checks"]),
                vcp["vcp_score_100"],
                mm_record["vcp_pass"],
                json.dumps(vcp["components"]),
                json.dumps(vcp["swing_waves"]),
                plan["pivot"],
                plan["last_low"],
                mm_record["atr14"],
                mm_record["avg_vol50"],
                mm_record["loose_base_warning"],
                plan["buy_zone_low"],
                plan["buy_zone_high"],
                plan["stop_loss"],
                plan["pivot_stop_pct"],
                plan["shares"],
                plan["position_weight_pct"],
                plan["r1_breakeven"],
                plan["r2_target"],
                plan["r3_target"],
                plan["gain_pct_to_2r"],
                days_to_earn,
            ),
        )

        vr = val_by_ticker[t]
        conn.execute(
            """
            INSERT OR REPLACE INTO valuation_and_scores (
                ticker, as_of_date, gate_status, gate_flags_json,
                beneish_m_score, altman_z_score, sloan_accruals,
                enterprise_value, ev_ebit, ev_ebitda, fcf_ev, shareholder_yield,
                roic_5y_median, wacc_est, gp_to_assets, piotroski_f_score, piotroski_details_json,
                net_debt_to_ebitda, interest_coverage, asset_growth_yoy,
                routed_metric_name, routed_metric_value,
                val_score, qual_score, safety_score, total_score,
                iv_dcf, iv_multiple, iv_fcf, iv_base, fcf_cagr_5y, reverse_dcf_implied_g,
                mos_required, buy_ceiling_price, strong_buy_price, price_to_iv_ratio,
                ncav_per_share, action_signal
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                t,
                as_of_date,
                "EXCLUDED_LIQUIDITY" if vr["gate_status"]=="DATA_PENDING" and not supports_pending else vr["gate_status"],
                json.dumps(vr["gate_flags"]),
                vr["beneish_m_score"],
                vr["altman_z_score"],
                vr["sloan_accruals"],
                vr["enterprise_value"],
                vr["ev_ebit"],
                vr["ev_ebitda"],
                vr["fcf_ev"],
                vr["shareholder_yield"],
                vr["roic_5y_median"],
                vr["wacc_est"],
                vr["gp_to_assets"],
                vr["piotroski_f_score"],
                json.dumps(vr["piotroski_details"]),
                vr["net_debt_to_ebitda"],
                vr["interest_coverage"],
                vr["asset_growth_yoy"],
                vr["routed_metric_name"],
                vr["routed_metric_value"],
                vr["val_score"],
                vr["qual_score"],
                vr["safety_score"],
                vr["total_score"],
                vr["iv_dcf"],
                vr["iv_multiple"],
                vr["iv_fcf"],
                vr["iv_base"],
                vr["fcf_cagr_5y"],
                vr["reverse_dcf_implied_g"],
                vr["mos_required"],
                vr["buy_ceiling_price"],
                vr["strong_buy_price"],
                vr["price_to_iv_ratio"],
                vr["ncav_per_share"],
                vr["action_signal"],
            ),
        )

    # Refresh Exit Alerts for open portfolio positions
    refresh_portfolio_exit_alerts(conn, as_of_date, val_by_ticker, bars_by_ticker)

    return {"as_of_date": as_of_date, "scored_count": len(bars_by_ticker)}


def refresh_portfolio_exit_alerts(
    conn: sqlite3.Connection,
    as_of_date: str,
    val_by_ticker: dict[str, dict[str, Any]],
    bars_by_ticker: dict[str, pd.DataFrame],
) -> None:
    """Scan all open portfolio positions through Value Exit Engine & MM 7-Stage Exit State Machine."""
    open_positions = conn.execute(
        "SELECT * FROM portfolio_positions WHERE is_open = 1"
    ).fetchall()
    if not open_positions:
        return

    # Compute total portfolio equity across open positions + cash baseline
    pos_list = [dict(p) for p in open_positions]
    total_pos_val = 0.0
    for p in pos_list:
        t = p["ticker"]
        px = float(bars_by_ticker[t]["close_price"].iloc[-1]) if t in bars_by_ticker else float(p["avg_cost_basis"])
        total_pos_val += float(p["shares_held"]) * px
    rm_row = conn.execute("SELECT account_equity FROM risk_manager_state WHERE id = 1").fetchone()
    total_portfolio_val = max(float(rm_row["account_equity"]) if rm_row else 100_000.0, total_pos_val)

    # Best watchlist candidate for EXIT-04 opportunity cost swap
    candidates = [
        v for v in val_by_ticker.values()
        if v["gate_status"] in ("PASS", "SECTOR_ROUTED")
        and v.get("action_signal") in ("STRONG_BUY", "ACTIONABLE_BUY")
        and (v.get("iv_base") or 0) > 0
    ]
    candidates.sort(
        key=lambda v: ((v["iv_base"] / max(v["price"], 0.01)) ** (1.0 / 3.0) - 1.0),
        reverse=True,
    )
    best_candidate = candidates[0] if candidates else None

    # Clear unacknowledged auto-generated alerts so repeated runs stay idempotent


    as_of_dt = datetime.strptime(as_of_date, "%Y-%m-%d")

    for p in pos_list:
        t = p["ticker"]
        if t not in bars_by_ticker or t not in val_by_ticker:
            continue
        conn.execute("DELETE FROM exit_alerts WHERE acknowledged = 0 AND position_id = ?",(p["position_id"],))
        df = bars_by_ticker[t]
        ind = compute_technical_indicators(df)
        last = ind.iloc[-1]
        curr_px = float(last["_close"])
        entry_dt = datetime.strptime(p["entry_date"], "%Y-%m-%d")
        days_held = max(1, (as_of_dt - entry_dt).days)

        # Value Exit Engine (runs for VALUE and RESONANCE positions)
        if p["engine_type"] in ("VALUE", "RESONANCE"):
            val_alerts = evaluate_value_exits(
                position=p,
                valuation=val_by_ticker[t],
                current_price=curr_px,
                total_portfolio_value=total_portfolio_val,
                days_held=days_held,
                best_watchlist_candidate=best_candidate if best_candidate and best_candidate["ticker"] != t else None,
            )
            for a in val_alerts:
                conn.execute(
                    """
                    INSERT INTO exit_alerts (
                        position_id, ticker, engine_type, rule_code, severity,
                        sell_pct, recommended_action, trigger_snapshot_json, acknowledged
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0)
                    """,
                    (
                        p["position_id"],
                        t,
                        "VALUE",
                        a["rule_code"],
                        a["severity"],
                        a["sell_pct"],
                        a["recommended_action"],
                        json.dumps(a["snapshot"]),
                    ),
                )

        # MM 7-Stage Exit State Machine (runs for MM_VCP and RESONANCE positions)
        if p["engine_type"] in ("MM_VCP", "RESONANCE") and p["current_stop_loss"] is not None:
            mm_pos = MMPosition(
                ticker=t,
                entry=float(p["avg_cost_basis"]),
                initial_stop=float(p["initial_stop_loss"] or p["current_stop_loss"]),
                stop_loss=float(p["current_stop_loss"]),
                shares_initial=float(p["shares_initial"]),
                shares_rem=float(p["shares_held"]),
                days_held=days_held,
                free_roll_active=bool(p["free_roll_active"]),
                partial_sold_2r=bool(p["partial_sold_2r"]),
            )
            dte = last.get("days_to_earnings")
            bar = DailyBar(
                open=float(last["open_price"]),
                high=float(last["_high"]),
                low=float(last["_low"]),
                close=curr_px,
                volume=float(last["_vol"]),
                avg_vol50=float(last["vol_sma50"]) if pd.notna(last["vol_sma50"]) else float(last["_vol"]),
                ema21=float(last["ema21"]) if pd.notna(last["ema21"]) else curr_px,
                sma50=float(last["sma50"]) if pd.notna(last["sma50"]) else curr_px,
                sma200=float(last["sma200"]) if pd.notna(last["sma200"]) else curr_px,
                days_to_earnings=int(dte) if pd.notna(dte) else None,
            )
            mm_sigs = evaluate_exit_signals(mm_pos, bar)
            for s in mm_sigs:
                conn.execute(
                    """
                    INSERT INTO exit_alerts (
                        position_id, ticker, engine_type, rule_code, severity,
                        sell_pct, recommended_action, trigger_snapshot_json, acknowledged
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0)
                    """,
                    (
                        p["position_id"],
                        t,
                        "MM_VCP",
                        f"MM-{s['stage']}:{s['action']}",
                        s["severity"],
                        s["sell_pct"],
                        s["reason"],
                        json.dumps(s),
                    ),
                )
