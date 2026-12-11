from __future__ import annotations

import math
import sqlite3
from typing import Any

import numpy as np
import pandas as pd

from app.db import query_pit_financials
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


def compute_expectancy_matrices() -> dict[str, Any]:
    """Compute Expectancy E = W * R_win - (1 - W) * R_loss for -1.0R ideal vs -1.35R slippage."""
    win_rates = [0.30, 0.35, 0.40, 0.45, 0.50]
    avg_wins = [1.5, 2.0, 2.5, 3.0, 3.5]

    def _build(r_loss: float) -> list[dict[str, Any]]:
        rows = []
        for w in win_rates:
            cells = []
            for rw in avg_wins:
                exp = w * rw - (1.0 - w) * r_loss
                cells.append({
                    "avg_win_r": rw,
                    "expectancy_r": round(exp, 3),
                    "positive": exp > 0,
                })
            rows.append({"win_rate_pct": int(round(w * 100)), "cells": cells})
        return rows

    return {
        "avg_wins": avg_wins,
        "ideal_1_0r": _build(1.00),
        "slippage_1_35r": _build(1.35),
    }


def run_markov_monte_carlo(
    n_paths: int = 1000,
    n_trades: int = 120,
    seed: int = 42,
) -> dict[str, Any]:
    """
    Markov Regime-Switching Monte Carlo comparing Fixed 1.0% vs Progressive Exposure (0.25% - 1.50%).
    Bull (init 65%, stay 0.92): win_rate=0.48, win ~ U(1.8, 3.4), loss ~ U(0.85, 1.15)
    Choppy Bear (init 35%, stay 0.88): win_rate=0.22, win ~ U(1.2, 2.0), loss ~ U(0.95, 1.35)
    """
    rng = np.random.default_rng(seed)

    def _simulate_strategy(progressive: bool) -> dict[str, Any]:
        total_returns = np.zeros(n_paths)
        max_dds = np.zeros(n_paths)
        sample_paths: list[list[float]] = []

        for p in range(n_paths):
            regime = 1 if rng.random() < 0.65 else 0  # 1 = bull, 0 = choppy bear
            equity = 1.0
            peak = 1.0
            max_dd = 0.0
            rm = ProgressiveRiskManager(risk_tier=0.01)
            curve = [100.0]

            for _ in range(n_trades):
                if regime == 1:
                    is_win = rng.random() < 0.48
                    r_val = float(rng.uniform(1.8, 3.4)) if is_win else -float(rng.uniform(0.85, 1.15))
                    regime = 1 if rng.random() < 0.92 else 0
                else:
                    is_win = rng.random() < 0.22
                    r_val = float(rng.uniform(1.2, 2.0)) if is_win else -float(rng.uniform(0.95, 1.35))
                    regime = 0 if rng.random() < 0.88 else 1

                risk_pct = rm.risk_tier if progressive else 0.01
                equity *= max(0.05, 1.0 + risk_pct * r_val)
                if equity > peak:
                    peak = equity
                dd = (peak - equity) / peak
                if dd > max_dd:
                    max_dd = dd
                if progressive:
                    rm.record_closed_trade(r_val)
                if p < 5:
                    curve.append(round(equity * 100.0, 2))

            total_returns[p] = (equity - 1.0) * 100.0
            max_dds[p] = max_dd * 100.0
            if p < 5:
                sample_paths.append(curve)

        med_ret = float(np.median(total_returns))
        med_dd = float(np.median(max_dds))
        return {
            "strategy": "Progressive Exposure (0.25%-1.50%)" if progressive else "Fixed 1.0% Risk",
            "median_return_pct": round(med_ret, 1),
            "mean_return_pct": round(float(np.mean(total_returns)), 1),
            "median_max_dd_pct": round(med_dd, 1),
            "p95_max_dd_pct": round(float(np.percentile(max_dds, 95)), 1),
            "return_to_dd_ratio": round(med_ret / max(med_dd, 0.1), 2),
            "sample_paths": sample_paths,
        }

    return {
        "n_paths": n_paths,
        "n_trades": n_trades,
        "fixed": _simulate_strategy(progressive=False),
        "progressive": _simulate_strategy(progressive=True),
    }


class WalkForwardBacktester:
    """
    Survivorship-bias-free & zero-lookahead Walk-Forward Backtester.
    - Loads all securities including delisted tickers (`is_active = 0`) up to `delisted_date`.
    - Strictly filters `financial_statements_pit` by `available_date <= trade_date`.
    - Simulates next-day open entries and gap-down open stop fills (`fill = open` if `open < stop`).
    """

    def __init__(self, conn: sqlite3.Connection) -> None:
        self.conn = conn

    def run(
        self,
        mode: str = "RESONANCE",
        use_progressive_risk: bool = True,
        initial_equity: float = 100_000.0,
        slippage_bps: float = 10.0,
        lookback_days: int = 90,
        max_concurrent_positions: int = 5,
    ) -> dict[str, Any]:
        mode = mode.upper()
        sec_rows = self.conn.execute("SELECT * FROM securities ORDER BY ticker").fetchall()
        securities = {r["ticker"]: dict(r) for r in sec_rows}

        bar_rows = self.conn.execute(
            "SELECT * FROM daily_market_data ORDER BY trade_date ASC, ticker ASC"
        ).fetchall()
        if not bar_rows:
            return {"error": "No daily market data available"}

        df_all = pd.DataFrame([dict(r) for r in bar_rows])
        all_dates = sorted(df_all["trade_date"].unique().tolist())
        if len(all_dates) < 260:
            eval_start_idx = max(1, len(all_dates) - min(lookback_days, len(all_dates) - 2))
        else:
            eval_start_idx = max(254, len(all_dates) - lookback_days)

        # Build panel & indicator frames per ticker
        close_map: dict[str, pd.Series] = {}
        bars_by_ticker: dict[str, pd.DataFrame] = {}
        for t, grp in df_all.groupby("ticker"):
            g = grp.sort_values("trade_date").copy()
            g["dt"] = pd.to_datetime(g["trade_date"])
            g = g.set_index("dt")
            ind = compute_technical_indicators(g)
            bars_by_ticker[t] = ind
            close_map[t] = g["adj_close"].astype(float)

        close_panel = pd.DataFrame(close_map).sort_index()
        rs_res = compute_universe_rs_ranks(close_panel)
        rs_rank_df = rs_res["rs_rank"]

        # Preload all PIT financials and filter dynamically in Python by available_date <= date_str
        pit_rows = self.conn.execute(
            "SELECT * FROM financial_statements_pit ORDER BY ticker, period_end_date DESC"
        ).fetchall()
        pit_by_ticker: dict[str, list[dict[str, Any]]] = {}
        for r in pit_rows:
            d = dict(r)
            pit_by_ticker.setdefault(d["ticker"], []).append(d)

        equity = initial_equity
        peak_equity = initial_equity
        max_dd_pct = 0.0
        rm = ProgressiveRiskManager(risk_tier=0.01)

        active_positions: dict[str, dict[str, Any]] = {}
        pending_entries: list[dict[str, Any]] = []
        closed_trades: list[dict[str, Any]] = []
        equity_curve: list[dict[str, Any]] = []

        eval_dates = all_dates[eval_start_idx:]
        slip = slippage_bps / 10_000.0

        for step_idx, dt_str in enumerate(eval_dates):
            dt_ts = pd.to_datetime(dt_str)

            # 1. Execute pending next-day open entries
            still_slots = max(0, max_concurrent_positions - len(active_positions))
            for cand in pending_entries[:still_slots]:
                t = cand["ticker"]
                if t in active_positions or t not in bars_by_ticker:
                    continue
                t_df = bars_by_ticker[t]
                if dt_ts not in t_df.index:
                    continue
                bar_row = t_df.loc[dt_ts]
                open_px = float(bar_row["open_price"])
                fill_px = round(open_px * (1.0 + slip), 2)
                if fill_px <= 0:
                    continue

                # Recompute shares around open entry using candidate's stop or 7% max stop
                risk_tier = rm.risk_tier if use_progressive_risk else 0.01
                last_low = cand.get("last_low") or round(fill_px * 0.94, 2)
                atr14 = cand.get("atr14") or round(fill_px * 0.02, 2)
                plan = compute_trade_plan(
                    equity=equity,
                    pivot=fill_px,
                    last_low=min(last_low, fill_px * 0.98),
                    atr14=atr14,
                    risk_tier=risk_tier,
                    entry_price=fill_px,
                )
                shares = max(1, plan["shares"])
                stop_px = plan["stop_loss"]
                mm_pos = MMPosition(
                    ticker=t,
                    entry=fill_px,
                    initial_stop=stop_px,
                    stop_loss=stop_px,
                    shares_initial=float(shares),
                    shares_rem=float(shares),
                    days_held=0,
                )
                active_positions[t] = {
                    "mm_pos": mm_pos,
                    "entry_date": dt_str,
                    "entry_price": fill_px,
                    "realized_pnl": 0.0,
                    "risk_dollars": max(1.0, (fill_px - stop_px) * shares),
                    "reason": cand["reason"],
                }
            pending_entries = []

            # 2. Mark-to-market & evaluate Exits on existing positions (including gap-down & delistings!)
            to_close: list[str] = []
            for t, pos_wrap in active_positions.items():
                mm_pos: MMPosition = pos_wrap["mm_pos"]
                sec = securities[t]
                t_df = bars_by_ticker[t]
                if dt_ts not in t_df.index:
                    continue
                bar_row = t_df.loc[dt_ts]
                mm_pos.days_held += 1

                open_px = float(bar_row["open_price"])
                high_px = float(bar_row["_high"])
                low_px = float(bar_row["_low"])
                close_px = float(bar_row["_close"])

                # Delisting force-liquidation (captures survivorship-bias-free trap loss)
                if sec["is_active"] == 0 and sec["delisted_date"] and dt_str >= sec["delisted_date"]:
                    exit_px = round(max(0.01, open_px * (1.0 - slip)), 2)
                    pnl = (exit_px - mm_pos.entry) * mm_pos.shares_rem
                    pos_wrap["realized_pnl"] += pnl
                    equity += pnl
                    realized_r = pos_wrap["realized_pnl"] / pos_wrap["risk_dollars"]
                    if use_progressive_risk:
                        rm.record_closed_trade(realized_r)
                    closed_trades.append({
                        "ticker": t,
                        "entry_date": pos_wrap["entry_date"],
                        "exit_date": dt_str,
                        "entry_price": pos_wrap["entry_price"],
                        "exit_price": exit_px,
                        "shares": mm_pos.shares_initial,
                        "realized_r": round(realized_r, 3),
                        "pnl_usd": round(pos_wrap["realized_pnl"], 2),
                        "exit_reason": "DELISTED_LIQUIDATION",
                        "gap_down_fill": True,
                    })
                    to_close.append(t)
                    continue

                # Gap-down stop protection check at open!
                if open_px <= mm_pos.stop_loss:
                    fill_px = round(max(0.01, open_px * (1.0 - slip)), 2)
                    pnl = (fill_px - mm_pos.entry) * mm_pos.shares_rem
                    pos_wrap["realized_pnl"] += pnl
                    equity += pnl
                    realized_r = pos_wrap["realized_pnl"] / pos_wrap["risk_dollars"]
                    if use_progressive_risk:
                        rm.record_closed_trade(realized_r)
                    closed_trades.append({
                        "ticker": t,
                        "entry_date": pos_wrap["entry_date"],
                        "exit_date": dt_str,
                        "entry_price": pos_wrap["entry_price"],
                        "exit_price": fill_px,
                        "shares": mm_pos.shares_initial,
                        "realized_r": round(realized_r, 3),
                        "pnl_usd": round(pos_wrap["realized_pnl"], 2),
                        "exit_reason": "GAP_DOWN_STOP_OPEN",
                        "gap_down_fill": True,
                    })
                    to_close.append(t)
                    continue

                dte = bar_row.get("days_to_earnings")
                bar = DailyBar(
                    open=open_px,
                    high=high_px,
                    low=low_px,
                    close=close_px,
                    volume=float(bar_row["_vol"]),
                    avg_vol50=float(bar_row["vol_sma50"]) if pd.notna(bar_row["vol_sma50"]) else float(bar_row["_vol"]),
                    ema21=float(bar_row["ema21"]) if pd.notna(bar_row["ema21"]) else close_px,
                    sma50=float(bar_row["sma50"]) if pd.notna(bar_row["sma50"]) else close_px,
                    sma200=float(bar_row["sma200"]) if pd.notna(bar_row["sma200"]) else close_px,
                    days_to_earnings=int(dte) if pd.notna(dte) else None,
                )

                sigs = evaluate_exit_signals(mm_pos, bar)
                if sigs:
                    prev_rem = mm_pos.shares_rem
                    res = apply_exit_orders(mm_pos, sigs, bar)
                    sold = res["shares_sold"]
                    if sold > 0:
                        if any(s["action"] == "HARD_STOP_EXIT" for s in sigs):
                            exit_px = round(mm_pos.stop_loss * (1.0 - slip), 2)
                            reason = "HARD_STOP_EXIT"
                        else:
                            exit_px = round(close_px * (1.0 - slip), 2)
                            reason = sigs[-1]["action"]
                        pnl = (exit_px - mm_pos.entry) * sold
                        pos_wrap["realized_pnl"] += pnl
                        equity += pnl
                        if res["closed"] or prev_rem <= sold:
                            realized_r = pos_wrap["realized_pnl"] / pos_wrap["risk_dollars"]
                            if use_progressive_risk:
                                rm.record_closed_trade(realized_r)
                            closed_trades.append({
                                "ticker": t,
                                "entry_date": pos_wrap["entry_date"],
                                "exit_date": dt_str,
                                "entry_price": pos_wrap["entry_price"],
                                "exit_price": exit_px,
                                "shares": mm_pos.shares_initial,
                                "realized_r": round(realized_r, 3),
                                "pnl_usd": round(pos_wrap["realized_pnl"], 2),
                                "exit_reason": reason,
                                "gap_down_fill": False,
                            })
                            to_close.append(t)

            for t in to_close:
                active_positions.pop(t, None)

            # Update MTM equity curve
            unrealized = 0.0
            for t, pos_wrap in active_positions.items():
                mm_pos = pos_wrap["mm_pos"]
                if dt_ts in bars_by_ticker[t].index:
                    c_px = float(bars_by_ticker[t].loc[dt_ts]["_close"])
                    unrealized += (c_px - mm_pos.entry) * mm_pos.shares_rem
            mtm_equity = equity + unrealized
            if mtm_equity > peak_equity:
                peak_equity = mtm_equity
            dd = ((peak_equity - mtm_equity) / peak_equity) * 100.0
            if dd > max_dd_pct:
                max_dd_pct = dd
            equity_curve.append({
                "date": dt_str,
                "equity": round(mtm_equity, 2),
                "drawdown_pct": round(dd, 2),
                "open_positions": len(active_positions),
            })

            # 3. Every 5 trading days (or on day 0), scan for next-day open candidates using strictly PIT data
            if (step_idx % 5 == 0) and (len(active_positions) < max_concurrent_positions) and (step_idx < len(eval_dates) - 2):
                val_inputs = []
                mm_cands: dict[str, dict[str, Any]] = {}
                for t, sec in securities.items():
                    if sec["is_active"] == 0 and sec["delisted_date"] and dt_str >= sec["delisted_date"]:
                        continue
                    t_df = bars_by_ticker.get(t)
                    if t_df is None or dt_ts not in t_df.index:
                        continue
                    hist_df = t_df.loc[:dt_ts]
                    if len(hist_df) < 253:
                        continue
                    rs_val = rs_rank_df.loc[dt_ts, t] if (dt_ts in rs_rank_df.index and t in rs_rank_df.columns) else np.nan
                    rs_int = int(rs_val) if pd.notna(rs_val) else 50
                    trend = evaluate_trend_template(hist_df, rs_int)
                    vcp = detect_vcp_hybrid(hist_df)
                    mm_cands[t] = {"rs_rank": rs_int, "trend": trend, "vcp": vcp, "atr14": trend.get("atr14", 1.0)}

                    # Strictly PIT financial lookup: available_date <= dt_str
                    pit_all = [
                        r for r in pit_by_ticker.get(t, [])
                        if r["available_date"] <= dt_str
                    ]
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
                for t, mm in mm_cands.items():
                    if t in active_positions:
                        continue
                    vr = val_scored.get(t)
                    if not vr:
                        continue
                    if mode == "RESONANCE":
                        if vr["gate_status"] in ("PASS", "SECTOR_ROUTED") and mm["trend"]["trend_template_pass"] and mm["vcp"]["vcp_pass"] and (vr.get("price_to_iv_ratio") or 9.9) <= 1.15:
                            score = 0.5 * vr["total_score"] + 0.25 * mm["rs_rank"] + 0.25 * mm["vcp"]["vcp_score_100"]
                            ranked.append((score, {"ticker": t, "last_low": mm["vcp"]["last_low"], "atr14": mm["atr14"], "reason": "RESONANCE"}))
                    elif mode in ("MM_PROGRESSIVE", "MM_FIXED_1PCT"):
                        if mm["trend"]["trend_template_pass"] and mm["vcp"]["vcp_pass"]:
                            ranked.append((mm["rs_rank"] + mm["vcp"]["vcp_score_100"], {"ticker": t, "last_low": mm["vcp"]["last_low"], "atr14": mm["atr14"], "reason": "MM_VCP"}))
                    else:  # VALUE_COMPOSITE
                        if vr["gate_status"] in ("PASS", "SECTOR_ROUTED") and vr["action_signal"] in ("STRONG_BUY", "ACTIONABLE_BUY"):
                            ranked.append((vr["total_score"], {"ticker": t, "last_low": mm["vcp"]["last_low"], "atr14": mm["atr14"], "reason": "VALUE_BUY"}))
                ranked.sort(key=lambda x: x[0], reverse=True)
                pending_entries = [c for _, c in ranked]

        # Force close any remaining open positions at final bar for complete trade accounting
        final_dt = eval_dates[-1]
        final_ts = pd.to_datetime(final_dt)
        for t, pos_wrap in list(active_positions.items()):
            mm_pos = pos_wrap["mm_pos"]
            if final_ts in bars_by_ticker[t].index:
                c_px = float(bars_by_ticker[t].loc[final_ts]["_close"])
                pnl = (c_px - mm_pos.entry) * mm_pos.shares_rem
                pos_wrap["realized_pnl"] += pnl
                equity += pnl
                realized_r = pos_wrap["realized_pnl"] / pos_wrap["risk_dollars"]
                closed_trades.append({
                    "ticker": t,
                    "entry_date": pos_wrap["entry_date"],
                    "exit_date": final_dt,
                    "entry_price": pos_wrap["entry_price"],
                    "exit_price": round(c_px, 2),
                    "shares": mm_pos.shares_initial,
                    "realized_r": round(realized_r, 3),
                    "pnl_usd": round(pos_wrap["realized_pnl"], 2),
                    "exit_reason": "END_OF_WINDOW_MTM",
                    "gap_down_fill": False,
                })

        wins = [tr["realized_r"] for tr in closed_trades if tr["realized_r"] > 0]
        losses = [tr["realized_r"] for tr in closed_trades if tr["realized_r"] <= 0]
        win_rate = (len(wins) / len(closed_trades)) if closed_trades else 0.0
        avg_win_r = float(np.mean(wins)) if wins else 0.0
        avg_loss_r = float(np.mean(losses)) if losses else 0.0
        expectancy_r = win_rate * avg_win_r + (1.0 - win_rate) * avg_loss_r
        gross_win = sum(tr["pnl_usd"] for tr in closed_trades if tr["pnl_usd"] > 0)
        gross_loss = abs(sum(tr["pnl_usd"] for tr in closed_trades if tr["pnl_usd"] <= 0))
        profit_factor = (gross_win / gross_loss) if gross_loss > 0 else (9.99 if gross_win > 0 else 0.0)
        total_ret_pct = ((equity - initial_equity) / initial_equity) * 100.0

        return {
            "mode": mode,
            "use_progressive_risk": use_progressive_risk,
            "start_date": eval_dates[0],
            "end_date": eval_dates[-1],
            "initial_equity": initial_equity,
            "final_equity": round(equity, 2),
            "total_return_pct": round(total_ret_pct, 2),
            "max_drawdown_pct": round(max_dd_pct, 2),
            "trade_count": len(closed_trades),
            "win_rate_pct": round(win_rate * 100.0, 1),
            "avg_win_r": round(avg_win_r, 3),
            "avg_loss_r": round(avg_loss_r, 3),
            "expectancy_r": round(expectancy_r, 3),
            "slippage_danger_flag": avg_loss_r <= -1.25,
            "profit_factor": round(profit_factor, 2),
            "delisted_tickers_included": [
                t for t, s in securities.items() if s["is_active"] == 0
            ],
            "equity_curve": equity_curve,
            "closed_trades": closed_trades,
        }
