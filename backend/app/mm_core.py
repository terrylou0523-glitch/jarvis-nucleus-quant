from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

import numpy as np
import pandas as pd
from scipy.signal import argrelextrema


def compute_universe_rs_ranks(close_panel: pd.DataFrame) -> dict[str, Any]:
    """
    Compute cross-sectional Weighted RS raw scores and 1-99 integer ranks.
    Requires >= 253 valid closes for a stock to receive a valid RS score on a given date;
    NaN rows (e.g. < 253 trading days) are excluded from the cross-sectional denominator.
    """
    if close_panel.empty:
        return {"rs_raw": pd.DataFrame(), "rs_rank": pd.DataFrame()}

    r63 = close_panel / close_panel.shift(63) - 1.0
    r126 = close_panel / close_panel.shift(126) - 1.0
    r189 = close_panel / close_panel.shift(189) - 1.0
    r252 = close_panel / close_panel.shift(252) - 1.0
    rs_raw = 0.4 * r63 + 0.2 * r126 + 0.2 * r189 + 0.2 * r252

    rs_rank = pd.DataFrame(np.nan, index=rs_raw.index, columns=rs_raw.columns)
    for dt in rs_raw.index:
        row = rs_raw.loc[dt].dropna()
        n = len(row)
        if n == 0:
            continue
        if n == 1:
            rs_rank.loc[dt, row.index[0]] = 50
        else:
            ranks = row.rank(method="min", ascending=True)
            pct = (ranks - 1.0) / (n - 1.0)
            rs_rank.loc[dt, row.index] = np.round(pct * 98.0 + 1.0).astype(int)

    return {"rs_raw": rs_raw, "rs_rank": rs_rank}


def compute_technical_indicators(df: pd.DataFrame) -> pd.DataFrame:
    """Compute SMA20, SMA50, SMA150, SMA200, EMA21, ATR10, ATR14, ATR50, Vol_SMA5/50, BBW."""
    out = df.copy()
    close_col = "adj_close" if "adj_close" in out.columns and out["adj_close"].notna().all() else "close"
    if close_col not in out.columns and "close_price" in out.columns:
        close_col = "close_price"
    high_col = "high" if "high" in out.columns else "high_price"
    low_col = "low" if "low" in out.columns else "low_price"
    vol_col = "volume"

    close = out[close_col].astype(float)
    high = out[high_col].astype(float)
    low = out[low_col].astype(float)
    vol = out[vol_col].astype(float)

    out["_close"] = close
    out["_high"] = high
    out["_low"] = low
    out["_vol"] = vol

    out["sma20"] = close.rolling(20).mean()
    out["std20"] = close.rolling(20).std(ddof=0)
    out["sma50"] = close.rolling(50).mean()
    out["sma150"] = close.rolling(150).mean()
    out["sma200"] = close.rolling(200).mean()
    out["ema21"] = close.ewm(span=21, adjust=False).mean()

    prev_close = close.shift(1)
    tr = pd.concat(
        [
            high - low,
            (high - prev_close).abs(),
            (low - prev_close).abs(),
        ],
        axis=1,
    ).max(axis=1)
    out["tr"] = tr
    out["atr10"] = tr.rolling(10).mean()
    out["atr14"] = tr.rolling(14).mean()
    out["atr50"] = tr.rolling(50).mean()

    out["vol_sma5"] = vol.rolling(5).mean()
    out["vol_sma50"] = vol.rolling(50).mean()
    out["bbw"] = np.where(out["sma20"] > 0, (4.0 * out["std20"]) / out["sma20"], np.nan)
    return out


def evaluate_trend_template(
    df: pd.DataFrame,
    rs_rank: int | float | None,
    strict_3b: bool = False,
    strict_6b: bool = False,
) -> dict[str, Any]:
    """
    Evaluate all 8 conditions of Mark Minervini's Stage 2 Trend Template.
    Requires >= 252 bars (>= 284 bars if strict_3b=True).
    """
    min_bars = 284 if strict_3b else 252
    if df is None or len(df) < min_bars:
        return {
            "trend_template_pass": False,
            "insufficient_history": True,
            "bars_available": 0 if df is None else len(df),
            "bars_required": min_bars,
            "checks": {},
        }

    ind = compute_technical_indicators(df)
    last = ind.iloc[-1]
    close_now = float(last["_close"])
    sma50 = float(last["sma50"])
    sma150 = float(last["sma150"])
    sma200_now = float(last["sma200"])
    sma200_1m_ago = float(ind["sma200"].iloc[-22])
    sma200_4m_ago = float(ind["sma200"].iloc[-85]) if len(ind) >= 284 else float("nan")

    low_52w = float(ind["_low"].iloc[-252:].min())
    high_52w = float(ind["_high"].iloc[-252:].max())

    c1 = (close_now > sma150) and (close_now > sma200_now)
    c2 = sma150 > sma200_now
    c3a = pd.notna(sma200_1m_ago) and (sma200_now > sma200_1m_ago)
    c3b = pd.notna(sma200_4m_ago) and (sma200_now > sma200_4m_ago)
    c3 = (c3a and c3b) if strict_3b else c3a
    c4 = (sma50 > sma150) and (sma50 > sma200_now)
    c5 = close_now > sma50
    low_mult = 1.30 if strict_6b else 1.25
    c6 = close_now >= low_mult * low_52w
    c7 = close_now >= 0.75 * high_52w
    c8 = (rs_rank is not None) and (not math.isnan(float(rs_rank))) and (float(rs_rank) >= 70)

    checks = {
        "1_price_gt_sma150_200": bool(c1),
        "2_sma150_gt_sma200": bool(c2),
        "3_sma200_uptrend_1m": bool(c3a),
        "3b_sma200_uptrend_4m": bool(c3b) if len(ind) >= 284 else None,
        "4_sma50_gt_sma150_200": bool(c4),
        "5_price_gt_sma50": bool(c5),
        "6_above_52w_low": bool(c6),
        "7_within_25pct_52w_high": bool(c7),
        "8_rs_rank_ge_70": bool(c8),
    }
    passed = all([c1, c2, c3, c4, c5, c6, c7, c8])
    return {
        "trend_template_pass": bool(passed),
        "insufficient_history": False,
        "bars_available": len(ind),
        "bars_required": min_bars,
        "close": round(close_now, 2),
        "sma50": round(sma50, 2),
        "sma150": round(sma150, 2),
        "sma200": round(sma200_now, 2),
        "ema21": round(float(last["ema21"]), 2),
        "low_52w": round(low_52w, 2),
        "high_52w": round(high_52w, 2),
        "atr14": round(float(last["atr14"]), 4) if pd.notna(last["atr14"]) else 0.0,
        "avg_vol50": round(float(last["vol_sma50"]), 2) if pd.notna(last["vol_sma50"]) else 0.0,
        "checks": checks,
    }


def detect_vcp_hybrid(df: pd.DataFrame) -> dict[str, Any]:
    """
    75-Day Hybrid Quantitative VCP Detector (0-100 score, weights 40/20/20/20).
    Recommends passing when vcp_score_100 >= 60 and d3 <= 0.08.
    """
    if df is None or len(df) < 75:
        return {
            "vcp_score_100": 0.0,
            "vcp_pass": False,
            "insufficient_history": True,
            "d1": None,
            "d2": None,
            "d3": None,
            "atr_ratio": None,
            "vol_ratio": None,
            "bbw_pct_120": None,
            "components": {},
        }

    ind = compute_technical_indicators(df)
    seg1 = ind.iloc[-75:-50]
    seg2 = ind.iloc[-50:-25]
    seg3 = ind.iloc[-25:]

    def _depth(seg: pd.DataFrame) -> float:
        hi = float(seg["_high"].max())
        lo = float(seg["_low"].min())
        return (hi - lo) / hi if hi > 0 else 1.0

    d1 = _depth(seg1)
    d2 = _depth(seg2)
    d3 = _depth(seg3)

    contraction_ok = (d1 > d2 > d3) and (d1 <= 0.35) and (d3 <= 0.08)
    score_contraction = 40 if contraction_ok else 0

    last = ind.iloc[-1]
    atr10 = float(last["atr10"]) if pd.notna(last["atr10"]) else 0.0
    atr50 = float(last["atr50"]) if pd.notna(last["atr50"]) else 0.0
    atr_ratio = (atr10 / atr50) if atr50 > 0 else 999.0
    score_atr = 20 if (atr50 > 0 and atr_ratio < 0.75) else 0

    vol5 = float(last["vol_sma5"]) if pd.notna(last["vol_sma5"]) else 0.0
    vol50 = float(last["vol_sma50"]) if pd.notna(last["vol_sma50"]) else 0.0
    vol_ratio = (vol5 / vol50) if vol50 > 0 else 999.0
    score_vdu = 20 if (vol50 > 0 and vol_ratio < 0.75) else 0

    bbw_valid = ind["bbw"].dropna()
    if len(bbw_valid) > 0:
        bbw_win = bbw_valid.iloc[-120:]
        bbw_curr = float(bbw_win.iloc[-1])
        if len(bbw_win) == 1:
            bbw_pct_120 = 0.5
        else:
            bbw_pct_120 = float((bbw_win <= bbw_curr).sum() - 1) / float(len(bbw_win) - 1)
    else:
        bbw_pct_120 = 1.0
    score_bbw = 20 if bbw_pct_120 <= 0.25 else 0

    total = float(score_contraction + score_atr + score_vdu + score_bbw)
    vcp_pass = bool(total >= 60.0 and d3 <= 0.08)

    pivot = float(seg3["_high"].max())
    last_low = float(seg3["_low"].iloc[-15:].min())

    return {
        "vcp_score_100": total,
        "vcp_pass": vcp_pass,
        "insufficient_history": False,
        "d1": round(d1, 4),
        "d2": round(d2, 4),
        "d3": round(d3, 4),
        "atr_ratio": round(atr_ratio, 4) if atr_ratio < 900 else None,
        "vol_ratio": round(vol_ratio, 4) if vol_ratio < 900 else None,
        "bbw_pct_120": round(bbw_pct_120, 4),
        "pivot_price": round(pivot, 2),
        "last_low": round(last_low, 2),
        "components": {
            "contraction_40": score_contraction,
            "atr_compression_20": score_atr,
            "volume_dry_up_20": score_vdu,
            "bbw_squeeze_20": score_bbw,
        },
    }


def detect_vcp_swing_waves(df: pd.DataFrame, lookback: int = 90, order: int = 4) -> dict[str, Any]:
    """
    Swing-Wave VCP Detector using scipy.signal.argrelextrema(order=4..5).
    Identifies peak -> trough contraction waves and verifies strictly decreasing wave depths.
    """
    if df is None or len(df) < max(30, order * 3):
        return {"waves": [], "wave_count": 0, "strictly_decreasing": False}

    sub = df.iloc[-lookback:].copy().reset_index(drop=True)
    high_col = "_high" if "_high" in sub.columns else ("high" if "high" in sub.columns else "high_price")
    low_col = "_low" if "_low" in sub.columns else ("low" if "low" in sub.columns else "low_price")

    highs = sub[high_col].astype(float).to_numpy()
    lows = sub[low_col].astype(float).to_numpy()

    peak_idxs = argrelextrema(highs, np.greater, order=order)[0].tolist()
    if not peak_idxs:
        peak_idxs = argrelextrema(highs, np.greater_equal, order=order)[0].tolist()
    trough_idxs = argrelextrema(lows, np.less, order=order)[0].tolist()
    if not trough_idxs:
        trough_idxs = argrelextrema(lows, np.less_equal, order=order)[0].tolist()

    # Deduplicate adjacent plateaus keeping the highest peak / lowest trough within `order` bars
    def _dedupe(idxs: list[int], arr: np.ndarray, pick_max: bool) -> list[int]:
        if not idxs:
            return []
        cleaned = [idxs[0]]
        for idx in idxs[1:]:
            if idx - cleaned[-1] <= order:
                if (pick_max and arr[idx] >= arr[cleaned[-1]]) or (not pick_max and arr[idx] <= arr[cleaned[-1]]):
                    cleaned[-1] = idx
            else:
                cleaned.append(idx)
        return cleaned

    peak_idxs = _dedupe(peak_idxs, highs, pick_max=True)
    trough_idxs = _dedupe(trough_idxs, lows, pick_max=False)

    waves: list[dict[str, Any]] = []
    for i, p_idx in enumerate(peak_idxs):
        next_p_idx = peak_idxs[i + 1] if i + 1 < len(peak_idxs) else len(sub)
        candidate_troughs = [t for t in trough_idxs if p_idx < t < next_p_idx]
        if candidate_troughs:
            t_idx = min(candidate_troughs, key=lambda t: lows[t])
        elif p_idx + 1 < next_p_idx:
            rel_t = int(np.argmin(lows[p_idx + 1 : next_p_idx]))
            t_idx = p_idx + 1 + rel_t
        else:
            continue

        peak_px = float(highs[p_idx])
        trough_px = float(lows[t_idx])
        if peak_px <= 0:
            continue
        depth_pct = (peak_px - trough_px) / peak_px * 100.0
        if depth_pct <= 0.2:
            continue
        waves.append({
            "wave_num": len(waves) + 1,
            "peak_bar": p_idx,
            "trough_bar": t_idx,
            "peak_price": round(peak_px, 2),
            "trough_price": round(trough_px, 2),
            "depth_pct": round(depth_pct, 2),
        })

    # Keep the latest monotonic suffix if an earlier rally peak preceded the base
    strictly_decreasing = len(waves) >= 2 and all(
        waves[i]["depth_pct"] > waves[i + 1]["depth_pct"] for i in range(len(waves) - 1)
    )
    if not strictly_decreasing and len(waves) >= 3:
        tail_waves = waves[-3:]
        if all(tail_waves[i]["depth_pct"] > tail_waves[i + 1]["depth_pct"] for i in range(len(tail_waves) - 1)):
            waves = tail_waves
            for idx, w in enumerate(waves, start=1):
                w["wave_num"] = idx
            strictly_decreasing = True

    return {
        "waves": waves,
        "wave_count": len(waves),
        "strictly_decreasing": bool(strictly_decreasing),
    }


def evaluate_vcp_ensemble(df: pd.DataFrame, order: int = 4) -> dict[str, Any]:
    """Run both 75-day Hybrid VCP and Swing-Wave VCP detectors and fuse pivot/last_low."""
    hybrid = detect_vcp_hybrid(df)
    swing = detect_vcp_swing_waves(df, lookback=90, order=order)
    pivot = hybrid.get("pivot_price")
    last_low = hybrid.get("last_low")
    if swing["waves"]:
        last_wave = swing["waves"][-1]
        if last_low is None or last_wave["trough_price"] > 0:
            last_low = min(last_low, last_wave["trough_price"]) if last_low else last_wave["trough_price"]
            # Prefer recent final wave trough when wave depth is tighter than 25d low
            if abs(last_wave["peak_price"] - (pivot or last_wave["peak_price"])) / max(pivot or 1.0, 1.0) <= 0.05:
                last_low = last_wave["trough_price"]
    return {
        **hybrid,
        "swing_waves": swing["waves"],
        "swing_wave_count": swing["wave_count"],
        "swing_strictly_decreasing": swing["strictly_decreasing"],
        "pivot_price": pivot,
        "last_low": last_low,
    }


def compute_trade_plan(
    equity: float,
    pivot: float,
    last_low: float,
    atr14: float,
    risk_tier: float = 0.01,
    theta_max: float = 0.08,
    c_max: float = 0.03,
    w_max: float = 0.25,
    entry_price: float | None = None,
) -> dict[str, Any]:
    """
    Compute exact MM dynamic stop-loss, buy zone [B_low, B_high], shares, and 1R/2R/3R targets.
    """
    if pivot <= 0 or equity <= 0:
        raise ValueError("pivot and equity must be positive")

    s_tech = max(last_low - 0.2 * atr14, pivot * (1.0 - theta_max))
    s_noise = pivot - 0.8 * atr14
    stop_loss = round(max(min(s_tech, s_noise), pivot * (1.0 - theta_max)), 2)

    buy_zone_low = round(pivot, 2)
    e_cap = stop_loss / (1.0 - theta_max)
    buy_zone_high = round(max(buy_zone_low, min(pivot * (1.0 + c_max), e_cap)), 2)

    eff_entry = float(entry_price) if entry_price is not None else pivot
    risk_per_share = eff_entry - stop_loss
    if risk_per_share <= 0:
        shares = 0
        risk_per_share = 0.01
    else:
        risk_budget_shares = math.floor((equity * risk_tier) / risk_per_share)
        weight_cap_shares = math.floor((equity * w_max) / eff_entry)
        shares = max(0, min(risk_budget_shares, weight_cap_shares))

    pos_value = shares * eff_entry
    pos_weight_pct = round((pos_value / equity) * 100.0, 2)
    acct_risk_pct = round(((shares * (eff_entry - stop_loss)) / equity) * 100.0, 2)

    pivot_stop_pct = round(((pivot - stop_loss) / pivot) * 100.0, 2)
    max_chase_stop_pct = round(((buy_zone_high - stop_loss) / buy_zone_high) * 100.0, 2)

    r_dist = eff_entry - stop_loss
    r1 = round(eff_entry + 1.0 * r_dist, 2)
    r2 = round(eff_entry + 2.0 * r_dist, 2)
    r3 = round(eff_entry + 3.0 * r_dist, 2)
    gain_pct_to_2r = round(((r2 / eff_entry) - 1.0) * 100.0, 2)

    raw_base_depth = (pivot - last_low) / pivot
    loose_base_warning = raw_base_depth > theta_max

    return {
        "pivot": round(pivot, 2),
        "last_low": round(last_low, 2),
        "atr14": round(atr14, 4),
        "entry_price": round(eff_entry, 2),
        "buy_zone_low": buy_zone_low,
        "buy_zone_high": buy_zone_high,
        "stop_loss": stop_loss,
        "pivot_stop_pct": pivot_stop_pct,
        "max_chase_stop_pct": max_chase_stop_pct,
        "shares": shares,
        "position_weight_pct": pos_weight_pct,
        "account_risk_pct": acct_risk_pct,
        "r1_breakeven": r1,
        "r2_target": r2,
        "r3_target": r3,
        "gain_pct_to_2r": gain_pct_to_2r,
        "raw_base_depth_pct": round(raw_base_depth * 100.0, 2),
        "loose_base_warning": bool(loose_base_warning),
    }


class ProgressiveRiskManager:
    """
    Manages Progressive Exposure risk tier (0.25% - 1.50%) across closed trades.
    Transitions occur ONLY upon full position closure (shares_rem == 0).
    """

    FLOOR = 0.0025
    CEILING = 0.015

    def __init__(
        self,
        risk_tier: float = 0.01,
        consecutive_wins: int = 0,
        consecutive_losses: int = 0,
    ) -> None:
        self.risk_tier = risk_tier
        self.consecutive_wins = consecutive_wins
        self.consecutive_losses = consecutive_losses

    def record_closed_trade(self, realized_r: float) -> float:
        if realized_r < 0:
            self.consecutive_losses += 1
            self.consecutive_wins = 0
            if self.consecutive_losses >= 2:
                self.risk_tier = max(self.FLOOR, round(self.risk_tier * 0.5, 6))
        elif realized_r > 0:
            self.consecutive_wins += 1
            self.consecutive_losses = 0
            if self.risk_tier < 0.0075 and self.consecutive_wins == 1:
                self.risk_tier = 0.0075
            elif self.consecutive_wins >= 2:
                if self.risk_tier >= 0.01:
                    self.risk_tier = self.CEILING
                else:
                    self.risk_tier = min(self.CEILING, round(self.risk_tier * 1.5, 6))
        return self.risk_tier

    def to_dict(self) -> dict[str, Any]:
        return {
            "risk_tier": self.risk_tier,
            "risk_tier_pct": round(self.risk_tier * 100.0, 2),
            "consecutive_wins": self.consecutive_wins,
            "consecutive_losses": self.consecutive_losses,
        }


@dataclass
class MMPosition:
    ticker: str
    entry: float
    initial_stop: float
    stop_loss: float
    shares_initial: float
    shares_rem: float
    days_held: int = 0
    free_roll_active: bool = False
    partial_sold_2r: bool = False
    flags_log: list[str] = field(default_factory=list)


@dataclass
class DailyBar:
    open: float
    high: float
    low: float
    close: float
    volume: float
    avg_vol50: float
    ema21: float
    sma50: float
    sma200: float
    days_to_earnings: int | None = None


def evaluate_exit_signals(position: MMPosition, bar: DailyBar) -> list[dict[str, Any]]:
    """
    7-Stage MM Exit State Machine.
    Engineering safeguards:
      - NEVER mutates position.shares_rem directly (execution layer handles shares_rem).
      - Enforces monotonically non-decreasing stop_loss ratchet (new_stop >= current_stop).
      - Handles High == Low safely with close_pos = 0.5.
      - Stage 1 HARD_STOP_EXIT aborts further evaluation on the bar.
    """
    signals: list[dict[str, Any]] = []
    initial_risk = max(position.entry - position.initial_stop, 0.01)
    r_mult = (bar.close - position.entry) / initial_risk
    cushion_pct = ((bar.close / position.entry) - 1.0) * 100.0

    # Stage 1: Hard Stop Exit
    if bar.low <= position.stop_loss:
        signals.append({
            "stage": "1",
            "action": "HARD_STOP_EXIT",
            "severity": "CRITICAL",
            "sell_pct": 1.0,
            "reason": f"Low {bar.low:.2f} <= Stop {position.stop_loss:.2f}",
            "r_mult": round(r_mult, 2),
        })
        return signals

    # Stage 2: Early Squat Warning (within 3 days of breakout on heavy volume)
    if (
        position.days_held <= 3
        and bar.close < position.entry * 0.985
        and bar.avg_vol50 > 0
        and bar.volume > 1.3 * bar.avg_vol50
    ):
        signals.append({
            "stage": "2",
            "action": "SQUAT_WARNING_TIGHTEN_STOP",
            "severity": "HIGH",
            "sell_pct": 0.5,
            "reason": (
                f"Day {position.days_held} squat: Close {bar.close:.2f} < -1.5% below entry "
                f"with Vol {bar.volume/bar.avg_vol50:.2f}x 50D avg"
            ),
            "r_mult": round(r_mult, 2),
        })

    # Stage 3: Move Stop to Breakeven (Free Roll at >= 1.5R)
    if (not position.free_roll_active) and r_mult >= 1.5:
        candidate_stop = round(position.entry * 1.002, 2)
        new_stop = max(position.stop_loss, candidate_stop)
        position.free_roll_active = True
        position.stop_loss = new_stop
        signals.append({
            "stage": "3",
            "action": "MOVE_STOP_TO_BREAKEVEN",
            "severity": "INFO",
            "sell_pct": 0.0,
            "new_stop_loss": new_stop,
            "reason": f"R-multiple {r_mult:.2f}R >= 1.5R — Activated Free Roll, stop raised to {new_stop:.2f}",
            "r_mult": round(r_mult, 2),
        })

    # Stage 4: Sell Into Strength Partial (>= 2.5R)
    if (not position.partial_sold_2r) and r_mult >= 2.5:
        position.partial_sold_2r = True
        signals.append({
            "stage": "4",
            "action": "SELL_INTO_STRENGTH_PARTIAL",
            "severity": "MEDIUM",
            "sell_pct": 0.5,
            "reason": f"R-multiple {r_mult:.2f}R >= 2.5R — Lock in 50% partial profit",
            "r_mult": round(r_mult, 2),
        })

    # Stage 5: Climax Top Exit
    close_pos = 0.5 if bar.high == bar.low else (bar.close - bar.low) / (bar.high - bar.low)
    ext_200 = (bar.close / bar.sma200 - 1.0) if bar.sma200 > 0 else 0.0
    if ext_200 > 0.70 and bar.avg_vol50 > 0 and bar.volume > 2.5 * bar.avg_vol50 and close_pos < 0.4:
        signals.append({
            "stage": "5",
            "action": "CLIMAX_TOP_EXIT",
            "severity": "CRITICAL",
            "sell_pct": 1.0,
            "reason": (
                f"Climax top: {ext_200*100:.1f}% above 200SMA, Vol {bar.volume/bar.avg_vol50:.2f}x, "
                f"close_pos={close_pos:.2f} < 0.40"
            ),
            "r_mult": round(r_mult, 2),
        })

    # Stage 6a & 6b: Moving Average Weakness Exits
    if bar.sma50 > 0 and bar.close < bar.sma50 and bar.avg_vol50 > 0 and bar.volume > 1.2 * bar.avg_vol50:
        signals.append({
            "stage": "6a",
            "action": "WEAKNESS_EXIT_50SMA",
            "severity": "HIGH",
            "sell_pct": 1.0,
            "reason": f"Close {bar.close:.2f} < 50SMA {bar.sma50:.2f} on {bar.volume/bar.avg_vol50:.2f}x volume",
            "r_mult": round(r_mult, 2),
        })
    elif (
        position.free_roll_active
        and bar.ema21 > 0
        and bar.close < bar.ema21
        and bar.avg_vol50 > 0
        and bar.volume > 1.3 * bar.avg_vol50
    ):
        signals.append({
            "stage": "6b",
            "action": "TRAILING_PARTIAL_21EMA",
            "severity": "MEDIUM",
            "sell_pct": 0.5,
            "reason": f"Close {bar.close:.2f} < 21EMA {bar.ema21:.2f} on {bar.volume/bar.avg_vol50:.2f}x volume",
            "r_mult": round(r_mult, 2),
        })

    # Stage 7: Pre-Earnings Gap Protection
    if bar.days_to_earnings is not None and bar.days_to_earnings <= 2 and cushion_pct < 12.0:
        signals.append({
            "stage": "7",
            "action": "EARNINGS_RISK_REDUCE",
            "severity": "CRITICAL",
            "sell_pct": 1.0,
            "reason": f"{bar.days_to_earnings}d to earnings with cushion {cushion_pct:.1f}% < 12.0%",
            "r_mult": round(r_mult, 2),
        })

    return signals


def apply_exit_orders(
    position: MMPosition,
    signals: list[dict[str, Any]],
    bar: DailyBar,
) -> dict[str, Any]:
    """
    Execution layer: processes signals returned by evaluate_exit_signals.
    - Any 100% sell overrides same-bar 50% partial sells.
    - Updates shares_rem and applies squat stop-tightening while preserving monotonic ratchet.
    """
    if not signals or position.shares_rem <= 0:
        return {"shares_sold": 0.0, "shares_rem": position.shares_rem, "closed": False, "stop_loss": position.stop_loss}

    has_full_exit = any(s["sell_pct"] >= 1.0 for s in signals)
    shares_sold = 0.0

    if has_full_exit:
        shares_sold = position.shares_rem
        position.shares_rem = 0.0
    else:
        for sig in signals:
            if sig["sell_pct"] > 0 and position.shares_rem > 0:
                qty = math.floor(position.shares_rem * sig["sell_pct"])
                if qty == 0 and position.shares_rem > 0:
                    qty = position.shares_rem
                position.shares_rem = max(0.0, position.shares_rem - qty)
                shares_sold += qty
            if sig["action"] == "SQUAT_WARNING_TIGHTEN_STOP" and position.shares_rem > 0:
                half_risk_stop = round(position.entry - 0.5 * (position.entry - position.initial_stop), 2)
                tightened = max(bar.low, half_risk_stop)
                position.stop_loss = max(position.stop_loss, round(tightened, 2))

    return {
        "shares_sold": shares_sold,
        "shares_rem": position.shares_rem,
        "closed": position.shares_rem <= 0,
        "stop_loss": position.stop_loss,
        "full_exit_override": has_full_exit,
    }
