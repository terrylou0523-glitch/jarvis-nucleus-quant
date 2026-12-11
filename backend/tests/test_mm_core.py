from __future__ import annotations

import math
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.mm_core import (
    DailyBar,
    MMPosition,
    ProgressiveRiskManager,
    apply_exit_orders,
    compute_trade_plan,
    compute_universe_rs_ranks,
    detect_vcp_hybrid,
    detect_vcp_swing_waves,
    evaluate_exit_signals,
    evaluate_trend_template,
)
from app.providers.seed_provider import _generate_vcp_bars, _trading_dates


def test_universe_rs_ranks_and_nan_exclusion():
    dates = pd.date_range("2025-01-01", periods=270, freq="B")
    # 5 stocks with >= 253 bars + 1 IPO stock with only 120 bars (should be NaN and not distort 1-99 range)
    panel = pd.DataFrame(index=dates)
    for idx, name in enumerate(["S1", "S2", "S3", "S4", "S5"]):
        drift = 0.0002 * (idx + 1)
        panel[name] = 100.0 * np.exp(np.arange(len(dates)) * drift)

    ipo_vals = [np.nan] * 150 + list(100.0 * np.exp(np.arange(120) * 0.005))
    panel["IPO_SHORT"] = ipo_vals

    res = compute_universe_rs_ranks(panel)
    ranks_last = res["rs_rank"].iloc[-1]
    assert pd.isna(ranks_last["IPO_SHORT"])
    assert int(ranks_last["S5"]) == 99
    assert int(ranks_last["S1"]) == 1
    assert int(ranks_last["S3"]) == 50


def test_trend_template_8_conditions_and_3b_history_gate():
    dates = _trading_dates("2026-12-09", 300)
    bars = _generate_vcp_bars(dates, start_px=40.0, pivot_px=100.0, seed=7)
    df = pd.DataFrame(bars)

    # Full 300 bars passes both standard and strict_3b (>= 284)
    res_std = evaluate_trend_template(df, rs_rank=85, strict_3b=False)
    res_3b = evaluate_trend_template(df, rs_rank=85, strict_3b=True)
    assert res_std["trend_template_pass"] is True
    assert res_3b["trend_template_pass"] is True

    # Low RS rank fails condition 8
    res_low_rs = evaluate_trend_template(df, rs_rank=65)
    assert res_low_rs["trend_template_pass"] is False
    assert res_low_rs["checks"]["8_rs_rank_ge_70"] is False

    # 260 bars passes standard (>= 252) but fails strict_3b (< 284)
    df_260 = df.iloc[-260:].reset_index(drop=True)
    assert evaluate_trend_template(df_260, rs_rank=85, strict_3b=False)["trend_template_pass"] is True
    res_short_3b = evaluate_trend_template(df_260, rs_rank=85, strict_3b=True)
    assert res_short_3b["trend_template_pass"] is False
    assert res_short_3b["insufficient_history"] is True


def test_vcp_hybrid_and_swing_wave_detectors():
    dates = _trading_dates("2026-12-09", 200)
    # Case A: Tight contracting VCP
    tight_bars = _generate_vcp_bars(dates, start_px=50.0, pivot_px=100.0, waves=(0.19, 0.10, 0.045), seed=11)
    df_tight = pd.DataFrame(tight_bars)
    res_a = detect_vcp_hybrid(df_tight)
    assert res_a["vcp_score_100"] >= 60.0
    assert res_a["d3"] <= 0.08
    assert res_a["vcp_pass"] is True

    # Swing wave detector should catch decreasing contractions
    sw_a = detect_vcp_swing_waves(df_tight, lookback=90, order=4)
    assert sw_a["wave_count"] >= 2
    assert sw_a["strictly_decreasing"] is True

    # Case B: Loose expanding base (12% -> 16% -> 22%)
    loose_bars = _generate_vcp_bars(dates, start_px=50.0, pivot_px=100.0, waves=(0.12, 0.16, 0.22), seed=12)
    df_loose = pd.DataFrame(loose_bars)
    res_b = detect_vcp_hybrid(df_loose)
    assert res_b["vcp_pass"] is False
    assert res_b["components"]["contraction_40"] == 0


def test_compute_trade_plan_exact_worked_scenarios():
    # Scenario 1: Tight VCP (4% depth)
    t1 = compute_trade_plan(equity=100_000.0, pivot=50.0, last_low=48.20, atr14=1.30, risk_tier=0.01)
    assert t1["stop_loss"] == 47.94
    assert t1["buy_zone_low"] == 50.00
    assert t1["buy_zone_high"] == 51.50
    assert t1["shares"] == 485
    assert t1["position_weight_pct"] == 24.25
    assert t1["r1_breakeven"] == 52.06
    assert t1["r2_target"] == 54.12
    assert t1["r3_target"] == 56.18
    assert t1["loose_base_warning"] is False

    # Scenario 2: Moderate VCP (7% depth)
    t2 = compute_trade_plan(equity=100_000.0, pivot=50.0, last_low=46.80, atr14=1.50, risk_tier=0.01)
    assert t2["stop_loss"] == 46.50
    assert t2["buy_zone_low"] == 50.00
    assert t2["buy_zone_high"] == 50.54
    assert t2["shares"] == 285
    assert t2["position_weight_pct"] == 14.25
    assert t2["r2_target"] == 57.00
    assert t2["loose_base_warning"] is False

    # Scenario 3: Loose Base (12% depth)
    t3 = compute_trade_plan(equity=100_000.0, pivot=50.0, last_low=44.00, atr14=1.80, risk_tier=0.01)
    assert t3["stop_loss"] == 46.00
    assert t3["buy_zone_low"] == 50.00
    assert t3["buy_zone_high"] == 50.00
    assert t3["shares"] == 250
    assert t3["position_weight_pct"] == 12.50
    assert t3["r2_target"] == 58.00
    assert t3["loose_base_warning"] is True


def test_progressive_risk_manager_transitions():
    rm = ProgressiveRiskManager(risk_tier=0.01)
    assert rm.record_closed_trade(-1.0) == 0.01       # 1 loss -> stay 1.0%
    assert rm.record_closed_trade(-1.0) == 0.005      # 2 losses -> halve to 0.50%
    assert rm.record_closed_trade(-1.0) == 0.0025     # 3 losses -> halve to 0.25% (floor)
    assert rm.record_closed_trade(-1.0) == 0.0025     # floor respected
    assert rm.record_closed_trade(2.1) == 0.0075      # 1 win below 0.75% -> recover to 0.75%
    assert rm.record_closed_trade(2.5) == 0.01125     # 2 wins -> 1.5x to 1.125%
    assert rm.record_closed_trade(2.0) == 0.015       # >= 1.0% -> jump to ceiling 1.50%


def test_exit_state_machine_day18_and_safeguards():
    # Worked Day-18 example from spec: entry=50, stop=47, days=18, close=57.80 (2.60R), dte=2 (+15.6% cushion)
    pos = MMPosition(ticker="LEAD", entry=50.0, initial_stop=47.0, stop_loss=47.0, shares_initial=300, shares_rem=300, days_held=18)
    bar = DailyBar(
        open=56.5, high=58.2, low=56.1, close=57.80,
        volume=1_200_000, avg_vol50=1_000_000,
        ema21=53.80, sma50=51.00, sma200=42.00,
        days_to_earnings=2,
    )
    sigs = evaluate_exit_signals(pos, bar)
    actions = [s["action"] for s in sigs]
    assert actions == ["MOVE_STOP_TO_BREAKEVEN", "SELL_INTO_STRENGTH_PARTIAL"]
    assert pos.free_roll_active is True
    assert pos.partial_sold_2r is True
    assert pos.stop_loss == 50.10
    # evaluate_exit_signals must NOT mutate shares_rem
    assert pos.shares_rem == 300

    res = apply_exit_orders(pos, sigs, bar)
    assert res["shares_sold"] == 150
    assert pos.shares_rem == 150

    # Safeguard: High == Low must not divide by zero (close_pos = 0.5 -> no climax exit)
    pos2 = MMPosition(ticker="LOCK", entry=50.0, initial_stop=46.0, stop_loss=46.0, shares_initial=100, shares_rem=100, days_held=10)
    flat_bar = DailyBar(open=90.0, high=90.0, low=90.0, close=90.0, volume=3_000_000, avg_vol50=1_000_000, ema21=80.0, sma50=70.0, sma200=50.0)
    sigs2 = evaluate_exit_signals(pos2, flat_bar)
    assert all(s["action"] != "CLIMAX_TOP_EXIT" for s in sigs2)

    # Safeguard: Monotonic stop ratchet (never lower stop_loss) & 100% exit overrides 50% partial in apply_exit_orders
    pos3 = MMPosition(ticker="OVRD", entry=50.0, initial_stop=46.0, stop_loss=52.0, shares_initial=200, shares_rem=200, days_held=20, free_roll_active=False)
    combo_bar = DailyBar(open=62.0, high=63.0, low=60.0, close=61.0, volume=1_500_000, avg_vol50=1_000_000, ema21=58.0, sma50=62.0, sma200=45.0, days_to_earnings=None)
    sigs3 = evaluate_exit_signals(pos3, combo_bar)
    # Stop remained >= 52.0 (did not drop to 50.10)
    assert pos3.stop_loss == 52.0
    # Triggers SELL_INTO_STRENGTH_PARTIAL (50%) and WEAKNESS_EXIT_50SMA (100%) -> 100% overrides 50%
    res3 = apply_exit_orders(pos3, sigs3, combo_bar)
    assert res3["full_exit_override"] is True
    assert res3["shares_sold"] == 200
    assert pos3.shares_rem == 0
