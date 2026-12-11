from __future__ import annotations

import json
import math
import sqlite3
from typing import Any

import numpy as np
import pandas as pd

from app.mm_core import (
    DailyBar,
    MMPosition,
    ProgressiveRiskManager,
    apply_exit_orders,
    compute_technical_indicators,
    compute_trade_plan,
    compute_universe_rs_ranks,
    detect_vcp_hybrid,
    evaluate_exit_signals,
    evaluate_trend_template,
)
from app.value_core import score_universe_value


def run_system_portfolio_simulation(
    conn: sqlite3.Connection,
    strategy_mode: str = "RESONANCE",
    initial_capital: float = 100_000.0,
    lookback_days: int = 75,
    slippage_bps: float = 10.0,
    max_positions: int = 6,
    persist: bool = True,
) -> dict[str, Any]:
    """
    Autonomous J.A.R.V.I.S. Real-Price System Paper Portfolio & Live Replay Backtest.
    Executes strictly on real historical & latest OHLCV prices in SQLite:
      - Zero look-ahead PIT financials (`available_date <= trade_date`)
      - Next-day real open fills (+ slippage) & gap-down stop fills
      - Enforces 5-layer risk rules (Max 20% single stock, Max 35% sector, Max 6% principal heat)
      - Keeps open positions LIVE at final real market close (does NOT force-close them)
    """
    mode = strategy_mode.upper().strip()
    if mode not in ("RESONANCE", "VALUE", "MM_VCP"):
        mode = "RESONANCE"

    sec_rows = conn.execute("SELECT * FROM securities ORDER BY ticker").fetchall()
    securities = {r["ticker"]: dict(r) for r in sec_rows}

    bar_rows = conn.execute(
        "SELECT * FROM daily_market_data ORDER BY trade_date ASC, ticker ASC"
    ).fetchall()
    if not bar_rows:
        return {"error": "No daily market data available"}

    df_all = pd.DataFrame([dict(r) for r in bar_rows])
    all_dates = sorted(df_all["trade_date"].unique().tolist())
    eval_start_idx = max(1, len(all_dates) - min(lookback_days, max(10, len(all_dates) - 2)))
    if len(all_dates) >= 260:
        eval_start_idx = max(253, len(all_dates) - lookback_days)
    eval_dates = all_dates[eval_start_idx:]

    bars_by_ticker: dict[str, pd.DataFrame] = {}
    close_map: dict[str, pd.Series] = {}
    for t, grp in df_all.groupby("ticker"):
        g = grp.copy()
        g["trade_date"] = pd.to_datetime(g["trade_date"])
        g = g.set_index("trade_date").sort_index()
        g = compute_technical_indicators(g)
        bars_by_ticker[str(t)] = g
        close_map[str(t)] = g["adj_close"].astype(float)

    close_panel = pd.DataFrame(close_map).sort_index()
    for t in bars_by_ticker:
        if securities.get(t, {}).get("is_active") == 1:
            close_panel[t] = close_panel[t].ffill(limit=3)
    rs_rank_df = compute_universe_rs_ranks(close_panel)["rs_rank"]

    pit_rows = conn.execute(
        "SELECT * FROM financial_statements_pit ORDER BY period_end_date DESC"
    ).fetchall()
    pit_by_ticker: dict[str, list[dict[str, Any]]] = {}
    for r in pit_rows:
        pit_by_ticker.setdefault(r["ticker"], []).append(dict(r))

    slip = slippage_bps / 10_000.0
    cash = float(initial_capital)
    realized_pnl_total = 0.0
    peak_equity = float(initial_capital)
    max_dd_pct = 0.0
    rm = ProgressiveRiskManager(risk_tier=0.01)

    active: dict[str, dict[str, Any]] = {}
    trade_ledger: list[dict[str, Any]] = []
    closed_r_list: list[tuple[float, float]] = []  # (realized_r, pnl_usd)
    equity_curve: list[dict[str, Any]] = []
    pending_entries: list[dict[str, Any]] = []

    for step_idx, dt_str in enumerate(eval_dates):
        dt_ts = pd.to_datetime(dt_str)

        # 1. Execute queued buys at today's REAL market open + slippage (guarded by 5-layer Risk Shield)
        if pending_entries and len(active) < max_positions:
            # Compute current MTM equity & sector/heat budgets
            cur_inv = 0.0
            cur_princ_risk = 0.0
            sec_val: dict[str, float] = {}
            for tk, pw in active.items():
                mp = pw["mm_pos"]
                px = float(bars_by_ticker[tk].loc[dt_ts]["open_price"]) if dt_ts in bars_by_ticker[tk].index else mp.entry
                mv = px * mp.shares_rem
                cur_inv += mv
                sec_val[pw["sector"]] = sec_val.get(pw["sector"], 0.0) + mv
                if not mp.free_roll_active and mp.stop_loss < mp.entry:
                    cur_princ_risk += max(0.0, (mp.entry - mp.stop_loss) * mp.shares_rem)
            cur_eq = max(1000.0, cash + cur_inv)

            for cand in pending_entries:
                if len(active) >= max_positions:
                    break
                tk = cand["ticker"]
                if tk in active or tk not in bars_by_ticker or dt_ts not in bars_by_ticker[tk].index:
                    continue
                row = bars_by_ticker[tk].loc[dt_ts]
                open_px = float(row["open_price"])
                if open_px <= 0:
                    continue
                fill_px = round(open_px * (1.0 + slip), 2)
                last_low = min(cand["last_low"], fill_px * 0.94)
                atr14 = cand["atr14"] or max(0.2, fill_px * 0.02)

                plan = compute_trade_plan(
                    equity=cur_eq,
                    pivot=fill_px,
                    last_low=last_low,
                    atr14=atr14,
                    risk_tier=rm.risk_tier,
                    w_max=0.20,
                    entry_price=fill_px,
                )
                stop_px = plan["stop_loss"]
                risk_ps = max(0.01, fill_px - stop_px)
                sec_name = securities[tk]["gics_sector"]

                # Enforce Layer 2 (Principal Heat <= 6%) & Layer 3 (Single <= 20%, Sector <= 35%) & Cash
                rem_heat_usd = max(0.0, cur_eq * 0.06 - cur_princ_risk)
                heat_shares = math.floor(rem_heat_usd / risk_ps)
                sec_room_usd = max(0.0, cur_eq * 0.35 - sec_val.get(sec_name, 0.0))
                sec_shares = math.floor(sec_room_usd / fill_px)
                cash_shares = math.floor((cash * 0.98) / fill_px)
                shares = min(plan["shares"], heat_shares, sec_shares, cash_shares)
                if shares <= 0:
                    continue

                notional = round(shares * fill_px, 2)
                cash -= notional
                cur_princ_risk += shares * risk_ps
                sec_val[sec_name] = sec_val.get(sec_name, 0.0) + notional

                mm_pos = MMPosition(
                    ticker=tk,
                    entry=fill_px,
                    initial_stop=stop_px,
                    stop_loss=stop_px,
                    shares_initial=float(shares),
                    shares_rem=float(shares),
                    days_held=0,
                )
                active[tk] = {
                    "mm_pos": mm_pos,
                    "sector": sec_name,
                    "entry_date": dt_str,
                    "entry_reason": cand["reason"],
                    "iv_base": cand.get("iv_base"),
                    "risk_dollars": max(1.0, shares * risk_ps),
                    "realized_pnl": 0.0,
                }
                trade_ledger.append({
                    "trade_date": dt_str,
                    "ticker": tk,
                    "action": "BUY",
                    "shares": float(shares),
                    "fill_price": fill_px,
                    "notional_usd": notional,
                    "pnl_usd": None,
                    "realized_r": None,
                    "strategy_mode": mode,
                    "reason": cand["reason"],
                })
        pending_entries = []

        # 2. Evaluate active system positions against today's REAL daily OHLCV bar
        to_close: list[str] = []
        for tk, pw in active.items():
            mm_pos: MMPosition = pw["mm_pos"]
            sec = securities[tk]
            t_df = bars_by_ticker[tk]
            if dt_ts not in t_df.index:
                if sec["is_active"] == 0 and sec["delisted_date"] and dt_str >= sec["delisted_date"]:
                    last_c = float(t_df["_close"].iloc[-1])
                    fill_px = round(last_c * 0.40, 2)
                    proceeds = fill_px * mm_pos.shares_rem
                    pnl = (fill_px - mm_pos.entry) * mm_pos.shares_rem
                    cash += proceeds
                    pw["realized_pnl"] += pnl
                    realized_pnl_total += pnl
                    real_r = round(pw["realized_pnl"] / pw["risk_dollars"], 2)
                    rm.record_closed_trade(real_r)
                    closed_r_list.append((real_r, pw["realized_pnl"]))
                    trade_ledger.append({
                        "trade_date": dt_str,
                        "ticker": tk,
                        "action": "SELL_EXIT",
                        "shares": mm_pos.shares_rem,
                        "fill_price": fill_px,
                        "notional_usd": round(proceeds, 2),
                        "pnl_usd": round(pnl, 2),
                        "realized_r": real_r,
                        "strategy_mode": mode,
                        "reason": "DELISTED_LIQUIDATION",
                    })
                    to_close.append(tk)
                continue

            row = t_df.loc[dt_ts]
            open_px = float(row["open_price"])
            high_px = float(row["high_price"])
            low_px = float(row["low_price"])
            close_px = float(row["_close"])
            mm_pos.days_held += 1

            # Gap-down open below stop fill at REAL open price
            if open_px <= mm_pos.stop_loss:
                fill_px = round(open_px * (1.0 - slip), 2)
                proceeds = fill_px * mm_pos.shares_rem
                pnl = (fill_px - mm_pos.entry) * mm_pos.shares_rem
                cash += proceeds
                pw["realized_pnl"] += pnl
                realized_pnl_total += pnl
                real_r = round(pw["realized_pnl"] / pw["risk_dollars"], 2)
                rm.record_closed_trade(real_r)
                closed_r_list.append((real_r, pw["realized_pnl"]))
                trade_ledger.append({
                    "trade_date": dt_str,
                    "ticker": tk,
                    "action": "SELL_EXIT",
                    "shares": mm_pos.shares_rem,
                    "fill_price": fill_px,
                    "notional_usd": round(proceeds, 2),
                    "pnl_usd": round(pnl, 2),
                    "realized_r": real_r,
                    "strategy_mode": mode,
                    "reason": "GAP_DOWN_STOP_FILL",
                })
                to_close.append(tk)
                continue

            # Value take-profit target (for VALUE / RESONANCE when price >= 1.35 * iv_base)
            iv_b = pw.get("iv_base")
            if mode in ("VALUE", "RESONANCE") and iv_b and iv_b > 0 and close_px >= iv_b * 1.35:
                fill_px = round(close_px * (1.0 - slip), 2)
                proceeds = fill_px * mm_pos.shares_rem
                pnl = (fill_px - mm_pos.entry) * mm_pos.shares_rem
                cash += proceeds
                pw["realized_pnl"] += pnl
                realized_pnl_total += pnl
                real_r = round(pw["realized_pnl"] / pw["risk_dollars"], 2)
                rm.record_closed_trade(real_r)
                closed_r_list.append((real_r, pw["realized_pnl"]))
                trade_ledger.append({
                    "trade_date": dt_str,
                    "ticker": tk,
                    "action": "SELL_EXIT",
                    "shares": mm_pos.shares_rem,
                    "fill_price": fill_px,
                    "notional_usd": round(proceeds, 2),
                    "pnl_usd": round(pnl, 2),
                    "realized_r": real_r,
                    "strategy_mode": mode,
                    "reason": "EXIT-02_VALUATION_135PCT_IV",
                })
                to_close.append(tk)
                continue

            # Standard 7-Stage MM Exit State Machine
            dte = row["days_to_earnings"] if "days_to_earnings" in row else None
            bar = DailyBar(
                open=open_px,
                high=high_px,
                low=low_px,
                close=close_px,
                volume=float(row["_vol"]),
                avg_vol50=float(row["vol_sma50"]) if pd.notna(row["vol_sma50"]) else float(row["_vol"]),
                ema21=float(row["ema21"]) if pd.notna(row["ema21"]) else close_px,
                sma50=float(row["sma50"]) if pd.notna(row["sma50"]) else close_px,
                sma200=float(row["sma200"]) if pd.notna(row["sma200"]) else close_px,
                days_to_earnings=int(dte) if pd.notna(dte) else None,
            )
            sigs = evaluate_exit_signals(mm_pos, bar)
            if sigs:
                for sg in sigs:
                    if sg["action"] == "MOVE_STOP_TO_BREAKEVEN":
                        trade_ledger.append({
                            "trade_date": dt_str,
                            "ticker": tk,
                            "action": "BREAKEVEN_LOCK",
                            "shares": mm_pos.shares_rem,
                            "fill_price": mm_pos.stop_loss,
                            "notional_usd": round(mm_pos.stop_loss * mm_pos.shares_rem, 2),
                            "pnl_usd": 0.0,
                            "realized_r": sg.get("r_mult"),
                            "strategy_mode": mode,
                            "reason": f"STAGE_3_FREE_ROLL_STOP_${mm_pos.stop_loss:.2f}",
                        })

                prev_rem = mm_pos.shares_rem
                res = apply_exit_orders(mm_pos, sigs, bar)
                sold = res["shares_sold"]
                if sold > 0:
                    is_hard = any(s["action"] == "HARD_STOP_EXIT" for s in sigs)
                    fill_px = round((mm_pos.stop_loss if is_hard else close_px) * (1.0 - slip), 2)
                    proceeds = fill_px * sold
                    pnl = (fill_px - mm_pos.entry) * sold
                    cash += proceeds
                    pw["realized_pnl"] += pnl
                    realized_pnl_total += pnl
                    closed_now = res["closed"] or prev_rem <= sold
                    reason = "HARD_STOP_EXIT" if is_hard else sigs[-1]["action"]
                    real_r = round(pw["realized_pnl"] / pw["risk_dollars"], 2) if closed_now else round(pnl / pw["risk_dollars"], 2)
                    trade_ledger.append({
                        "trade_date": dt_str,
                        "ticker": tk,
                        "action": "SELL_EXIT" if closed_now else "PARTIAL_SELL",
                        "shares": sold,
                        "fill_price": fill_px,
                        "notional_usd": round(proceeds, 2),
                        "pnl_usd": round(pnl, 2),
                        "realized_r": real_r,
                        "strategy_mode": mode,
                        "reason": reason,
                    })
                    if closed_now:
                        rm.record_closed_trade(real_r)
                        closed_r_list.append((real_r, pw["realized_pnl"]))
                        to_close.append(tk)

        for tk in to_close:
            active.pop(tk, None)

        # 3. Mark-to-market equity curve at today's REAL close
        inv_val = 0.0
        for tk, pw in active.items():
            mm_pos = pw["mm_pos"]
            c_px = float(bars_by_ticker[tk].loc[dt_ts]["_close"]) if dt_ts in bars_by_ticker[tk].index else mm_pos.entry
            inv_val += c_px * mm_pos.shares_rem
        mtm_eq = cash + inv_val
        if mtm_eq > peak_equity:
            peak_equity = mtm_eq
        dd = ((peak_equity - mtm_eq) / peak_equity) * 100.0
        if dd > max_dd_pct:
            max_dd_pct = dd
        equity_curve.append({
            "date": dt_str,
            "equity": round(mtm_eq, 2),
            "cash": round(cash, 2),
            "invested": round(inv_val, 2),
            "drawdown_pct": round(dd, 2),
            "open_count": len(active),
        })

        # 4. Scan every 5 trading days for strictly PIT next-day entries
        if (step_idx % 5 == 0) and (len(active) < max_positions) and (step_idx < len(eval_dates) - 1):
            val_inputs = []
            mm_cands: dict[str, dict[str, Any]] = {}
            for tk, sec in securities.items():
                if sec["is_active"] == 0 and sec["delisted_date"] and dt_str >= sec["delisted_date"]:
                    continue
                t_df = bars_by_ticker.get(tk)
                if t_df is None or dt_ts not in t_df.index:
                    continue
                hist_df = t_df.loc[:dt_ts]
                if len(hist_df) < 80:
                    continue
                rs_val = rs_rank_df.loc[dt_ts, tk] if (dt_ts in rs_rank_df.index and tk in rs_rank_df.columns) else np.nan
                rs_int = int(rs_val) if pd.notna(rs_val) else 50
                trend = evaluate_trend_template(hist_df, rs_int) if len(hist_df) >= 252 else {"trend_template_pass": False, "atr14": float(hist_df["atr14"].iloc[-1]) if pd.notna(hist_df["atr14"].iloc[-1]) else 1.0}
                vcp = detect_vcp_hybrid(hist_df)
                last_low_15 = float(hist_df["_low"].iloc[-15:].min())
                mm_cands[tk] = {
                    "rs_rank": rs_int,
                    "trend": trend,
                    "vcp": vcp,
                    "last_low": vcp.get("last_low") or last_low_15,
                    "atr14": trend.get("atr14") or (float(hist_df["_close"].iloc[-1]) * 0.02),
                }

                pit_all = [r for r in pit_by_ticker.get(tk, []) if r["available_date"] <= dt_str]
                pit_ttm = next((r for r in pit_all if r["period_type"] == "TTM"), None)
                pit_fy = [r for r in pit_all if r["period_type"] == "FY"]
                last_bar = hist_df.iloc[-1].to_dict()
                last_bar["sma_200"] = float(hist_df["sma200"].iloc[-1]) if pd.notna(hist_df["sma200"].iloc[-1]) else float(last_bar["close_price"])
                last_bar["momentum_6m"] = float(hist_df["_close"].iloc[-1] / hist_df["_close"].iloc[-127] - 1.0) if len(hist_df) > 126 else 0.0
                last_bar["momentum_6m_pct_rank"] = float(rs_int)
                val_inputs.append({
                    "security": sec,
                    "market_bar": last_bar,
                    "pit_ttm": pit_ttm or (pit_fy[0] if pit_fy else None),
                    "pit_fy_history": pit_fy,
                })

            val_scored = {r["ticker"]: r for r in score_universe_value(val_inputs)}
            ranked: list[tuple[float, dict[str, Any]]] = []
            for tk, mm in mm_cands.items():
                if tk in active:
                    continue
                vr = val_scored.get(tk)
                if not vr or vr["gate_status"] not in ("PASS", "SECTOR_ROUTED"):
                    continue
                st2_ok = bool(mm["trend"].get("trend_template_pass"))
                vcp_ok = bool(mm["vcp"].get("vcp_pass"))
                vcp_s = float(mm["vcp"].get("vcp_score_100") or 0.0)
                p_iv = float(vr.get("price_to_iv_ratio") or 9.9)

                if mode == "RESONANCE":
                    if (st2_ok and vcp_ok and p_iv <= 1.25) or (st2_ok and p_iv <= 0.90 and mm["rs_rank"] >= 70):
                        sc = 0.5 * vr["total_score"] + 0.25 * mm["rs_rank"] + 0.25 * vcp_s
                        tag = "PRIME_RESONANCE_VCP" if vcp_ok else "RESONANCE_VALUE_STAGE2"
                        ranked.append((sc, {"ticker": tk, "last_low": mm["last_low"], "atr14": mm["atr14"], "iv_base": vr.get("iv_base"), "reason": tag}))
                elif mode == "MM_VCP":
                    if st2_ok and (vcp_ok or (mm["rs_rank"] >= 78 and vcp_s >= 40)):
                        sc = mm["rs_rank"] + vcp_s
                        tag = "MM_STAGE2_VCP_BREAKOUT" if vcp_ok else "MM_STAGE2_RS_LEADER"
                        ranked.append((sc, {"ticker": tk, "last_low": mm["last_low"], "atr14": mm["atr14"], "iv_base": vr.get("iv_base"), "reason": tag}))
                else:  # VALUE
                    if vr["action_signal"] in ("STRONG_BUY", "ACTIONABLE_BUY") and int(vr.get("piotroski_f_score") or 0) >= 6:
                        sc = vr["total_score"] + max(0.0, (1.0 - p_iv) * 30.0)
                        ranked.append((sc, {"ticker": tk, "last_low": mm["last_low"], "atr14": mm["atr14"], "iv_base": vr.get("iv_base"), "reason": f"VALUE_{vr['action_signal']}"}))

            ranked.sort(key=lambda x: x[0], reverse=True)
            pending_entries = [c for _, c in ranked[:4]]

    # Build LIVE open positions snapshot marked to latest real close
    final_dt = eval_dates[-1]
    final_ts = pd.to_datetime(final_dt)
    open_positions_out: list[dict[str, Any]] = []
    unrealized_total = 0.0
    inv_final = 0.0
    for tk, pw in active.items():
        mm_pos = pw["mm_pos"]
        c_px = float(bars_by_ticker[tk].loc[final_ts]["_close"]) if final_ts in bars_by_ticker[tk].index else mm_pos.entry
        mv = c_px * mm_pos.shares_rem
        inv_final += mv
        upnl = (c_px - mm_pos.entry) * mm_pos.shares_rem
        unrealized_total += upnl
        upnl_pct = ((c_px / mm_pos.entry) - 1.0) * 100.0
        r_now = (c_px - mm_pos.entry) / max(0.01, mm_pos.entry - mm_pos.initial_stop)
        open_positions_out.append({
            "ticker": tk,
            "company_name": securities[tk]["company_name"],
            "gics_sector": pw["sector"],
            "strategy_mode": mode,
            "entry_date": pw["entry_date"],
            "entry_price": round(mm_pos.entry, 2),
            "shares_initial": mm_pos.shares_initial,
            "shares_held": mm_pos.shares_rem,
            "initial_stop": round(mm_pos.initial_stop, 2),
            "current_stop": round(mm_pos.stop_loss, 2),
            "free_roll_active": bool(mm_pos.free_roll_active),
            "partial_sold_2r": bool(mm_pos.partial_sold_2r),
            "current_price": round(c_px, 2),
            "market_value": round(mv, 2),
            "unrealized_pnl_usd": round(upnl, 2),
            "unrealized_pnl_pct": round(upnl_pct, 2),
            "current_r_multiple": round(r_now, 2),
            "entry_reason": pw["entry_reason"],
        })

    final_eq = round(cash + inv_final, 2)
    for op in open_positions_out:
        op["weight_pct"] = round((op["market_value"] / max(final_eq, 1.0)) * 100.0, 2)

    # Stats combining closed trades + MTM open performance
    wins = [p for r, p in closed_r_list if r > 0]
    losses = [abs(p) for r, p in closed_r_list if r <= 0]
    win_rate_pct = round((len(wins) / len(closed_r_list)) * 100.0, 1) if closed_r_list else (
        round((sum(1 for op in open_positions_out if op["unrealized_pnl_usd"] > 0) / max(1, len(open_positions_out))) * 100.0, 1)
    )
    gross_win = sum(wins) + sum(max(0.0, op["unrealized_pnl_usd"]) for op in open_positions_out)
    gross_loss = sum(losses) + sum(abs(min(0.0, op["unrealized_pnl_usd"])) for op in open_positions_out)
    profit_factor = round(gross_win / gross_loss, 2) if gross_loss > 0 else (9.99 if gross_win > 0 else 1.0)
    total_return_pct = round(((final_eq - initial_capital) / initial_capital) * 100.0, 2)

    if persist:
        conn.execute(
            """
            UPDATE system_portfolio_state
            SET strategy_mode = ?, initial_capital = ?, cash_balance = ?, equity_mtm = ?,
                realized_pnl = ?, unrealized_pnl = ?, max_drawdown_pct = ?, win_rate_pct = ?,
                profit_factor = ?, current_risk_tier = ?, start_date = ?, last_rebalance_date = ?,
                equity_curve_json = ?
            WHERE id = 1
            """,
            (
                mode, initial_capital, round(cash, 2), final_eq,
                round(realized_pnl_total, 2), round(unrealized_total, 2), round(max_dd_pct, 2),
                win_rate_pct, profit_factor, rm.risk_tier, eval_dates[0], final_dt,
                json.dumps(equity_curve),
            ),
        )
        conn.execute("DELETE FROM system_positions")
        for op in open_positions_out:
            conn.execute(
                """
                INSERT INTO system_positions (
                    ticker, gics_sector, strategy_mode, entry_date, entry_price, shares_initial, shares_held,
                    initial_stop, current_stop, free_roll_active, partial_sold_2r, current_price,
                    unrealized_pnl_usd, unrealized_pnl_pct, current_r_multiple, weight_pct, entry_reason
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    op["ticker"], op["gics_sector"], op["strategy_mode"], op["entry_date"], op["entry_price"],
                    op["shares_initial"], op["shares_held"], op["initial_stop"], op["current_stop"],
                    1 if op["free_roll_active"] else 0, 1 if op["partial_sold_2r"] else 0, op["current_price"],
                    op["unrealized_pnl_usd"], op["unrealized_pnl_pct"], op["current_r_multiple"],
                    op["weight_pct"], op["entry_reason"],
                ),
            )
        conn.execute("DELETE FROM system_trades")
        for tr in trade_ledger:
            conn.execute(
                """
                INSERT INTO system_trades (
                    trade_date, ticker, action, shares, fill_price, notional_usd,
                    pnl_usd, realized_r, strategy_mode, reason
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    tr["trade_date"], tr["ticker"], tr["action"], tr["shares"], tr["fill_price"],
                    tr["notional_usd"], tr["pnl_usd"], tr["realized_r"], tr["strategy_mode"], tr["reason"],
                ),
            )

    return {
        "strategy_mode": mode,
        "start_date": eval_dates[0],
        "as_of_date": final_dt,
        "initial_capital": initial_capital,
        "cash_balance": round(cash, 2),
        "invested_value": round(inv_final, 2),
        "equity_mtm": final_eq,
        "total_return_pct": total_return_pct,
        "realized_pnl_usd": round(realized_pnl_total, 2),
        "unrealized_pnl_usd": round(unrealized_total, 2),
        "max_drawdown_pct": round(max_dd_pct, 2),
        "win_rate_pct": win_rate_pct,
        "profit_factor": profit_factor,
        "current_risk_tier_pct": round(rm.risk_tier * 100.0, 2),
        "open_positions": open_positions_out,
        "trade_ledger": list(reversed(trade_ledger)),  # newest first
        "equity_curve": equity_curve,
    }


def get_system_portfolio(conn: sqlite3.Connection) -> dict[str, Any]:
    st = conn.execute("SELECT * FROM system_portfolio_state WHERE id = 1").fetchone()
    if not st or not st["last_rebalance_date"]:
        return run_system_portfolio_simulation(conn, strategy_mode="RESONANCE", persist=True)

    sd = dict(st)
    pos_rows = conn.execute(
        """
        SELECT sp.*, s.company_name
        FROM system_positions sp
        JOIN securities s ON s.ticker = sp.ticker
        ORDER BY sp.weight_pct DESC
        """
    ).fetchall()
    tr_rows = conn.execute(
        "SELECT * FROM system_trades ORDER BY trade_id DESC LIMIT 60"
    ).fetchall()

    open_pos = []
    inv_val = 0.0
    for pr in pos_rows:
        d = dict(pr)
        d["free_roll_active"] = bool(d["free_roll_active"])
        d["partial_sold_2r"] = bool(d["partial_sold_2r"])
        d["market_value"] = round(float(d["current_price"]) * float(d["shares_held"]), 2)
        inv_val += d["market_value"]
        open_pos.append(d)

    init_cap = max(1.0, float(sd["initial_capital"]))
    eq_mtm = float(sd["equity_mtm"])
    return {
        "strategy_mode": sd["strategy_mode"],
        "start_date": sd["start_date"],
        "as_of_date": sd["last_rebalance_date"],
        "initial_capital": init_cap,
        "cash_balance": round(float(sd["cash_balance"]), 2),
        "invested_value": round(inv_val, 2),
        "equity_mtm": round(eq_mtm, 2),
        "total_return_pct": round(((eq_mtm - init_cap) / init_cap) * 100.0, 2),
        "realized_pnl_usd": round(float(sd["realized_pnl"]), 2),
        "unrealized_pnl_usd": round(float(sd["unrealized_pnl"]), 2),
        "max_drawdown_pct": round(float(sd["max_drawdown_pct"]), 2),
        "win_rate_pct": round(float(sd["win_rate_pct"]), 1),
        "profit_factor": round(float(sd["profit_factor"]), 2),
        "current_risk_tier_pct": round(float(sd["current_risk_tier"]) * 100.0, 2),
        "open_positions": open_pos,
        "trade_ledger": [dict(r) for r in tr_rows],
        "equity_curve": json.loads(sd["equity_curve_json"] or "[]"),
    }
