from __future__ import annotations

import json
import math
import sqlite3
from datetime import datetime, timezone
from typing import Any

import numpy as np

from app.market_scanner import evaluate_market_regime
from app.mm_core import ProgressiveRiskManager
from app.market_policy import allowed_symbols, peer_group
from app.research_signals import correlated, risk_scale


def _returns(conn,ticker):
    rows=conn.execute("SELECT trade_date,adj_close FROM daily_market_data WHERE ticker=? ORDER BY trade_date DESC LIMIT 61",(ticker,)).fetchall()[::-1]
    return {b[0]:b[1]/a[1]-1 for a,b in zip(rows,rows[1:]) if a[1] and b[1]}


def _portfolio_sigma(conn, positions):
    if not positions:
        return 0., 0
    series = []
    for pos in positions:
        bars = conn.execute("SELECT trade_date, adj_close FROM daily_market_data WHERE ticker=? ORDER BY trade_date DESC LIMIT 61",
                            (pos["ticker"],)).fetchall()[::-1]
        series.append({b["trade_date"]: b["adj_close"]/a["adj_close"]-1 for a,b in zip(bars,bars[1:])
                       if a["adj_close"] and b["adj_close"]})
    dates = sorted(set.intersection(*(set(r) for r in series)))
    fallback = sum(p["market_value"]*.04 for p in positions)
    if len(dates)<20:
        return fallback, len(dates)
    moves = np.array([[r[d] for d in dates] for r in series])
    weights = np.array([p["market_value"] for p in positions])
    realized = float(np.std(weights @ moves, ddof=1))
    correlated = float(weights @ np.std(moves,axis=1,ddof=1))
    return math.sqrt(.8*realized**2+.2*correlated**2), len(dates)


def compute_risk_dashboard(conn: sqlite3.Connection, live_regime: bool = False) -> dict[str, Any]:
    """
    Compute complete 5-Layer Institutional Risk Dashboard:
      Layer 1: Macro Market Regime (SPY/QQQ/VIX + Distribution Days)
      Layer 2: Open Portfolio Heat Cap & Free-Roll Risk-Free Core
      Layer 3: Sector / Single-Position Concentration & Parametric VaR / Overnight Gap Stress
      Layer 4: Peak Equity Drawdown Circuit Breaker & Progressive Risk Ladder
      Layer 5: Critical Alert Sentinel & Pre-Trade Order Gatekeeper readiness
    """
    rm = dict(conn.execute("SELECT * FROM risk_manager_state WHERE id = 1").fetchone())
    pol_row = conn.execute("SELECT * FROM risk_control_policy WHERE id = 1").fetchone()
    policy = dict(pol_row) if pol_row else {
        "max_portfolio_heat_pct": 6.0,
        "max_single_position_pct": 20.0,
        "max_sector_exposure_pct": 35.0,
        "drawdown_halve_pct": 5.0,
        "drawdown_halt_pct": 8.0,
        "peak_equity": float(rm["account_equity"]),
        "regime_override": None,
    }

    account_equity = max(1.0, float(rm["account_equity"]))
    peak_equity = max(float(policy["peak_equity"]), account_equity)
    if peak_equity > float(policy["peak_equity"]):
        conn.execute("UPDATE risk_control_policy SET peak_equity = ? WHERE id = 1", (peak_equity,))

    current_drawdown_pct = round(max(0.0, (peak_equity - account_equity) / peak_equity * 100.0), 2)
    regime = evaluate_market_regime(conn, live_network=live_regime, override=policy.get("regime_override"))

    open_pos_rows = conn.execute(
        """
        SELECT p.*, s.company_name, s.gics_sector, s.gics_industry
        FROM portfolio_positions p
        JOIN securities s ON s.ticker = p.ticker
        WHERE p.is_open = 1
        ORDER BY p.position_id DESC
        """
    ).fetchall()

    positions_risk: list[dict[str, Any]] = []
    invested_value = 0.0
    total_open_risk_usd = 0.0
    total_principal_risk_usd = 0.0
    total_gap_loss_135r_usd = 0.0
    free_rolled_count = 0
    weighted_beta_num = 0.0
    market_date = conn.execute("SELECT MAX(trade_date) FROM daily_market_data").fetchone()[0]
    sector_totals: dict[str, float] = {}

    for pr in open_pos_rows:
        d = dict(pr)
        t = d["ticker"]
        shares = float(d["shares_held"])
        entry = float(d["avg_cost_basis"])
        bar = conn.execute(
            "SELECT close_price, beta_2y, trade_date FROM daily_market_data WHERE ticker = ? ORDER BY trade_date DESC LIMIT 1",
            (t,),
        ).fetchone()
        curr_px = float(bar["close_price"]) if bar else entry
        beta = float(bar["beta_2y"]) if (bar and bar["beta_2y"] is not None) else 1.0

        init_stop = float(d["initial_stop_loss"] or round(entry * 0.92, 2))
        stop_px = float(d["current_stop_loss"] or init_stop)
        mkt_val = curr_px * shares
        invested_value += mkt_val

        open_risk_usd = max(0.0, (curr_px - stop_px) * shares)
        is_free_rolled = bool(d["free_roll_active"]) or (stop_px >= entry)
        if is_free_rolled:
            free_rolled_count += 1
        principal_risk_usd = 0.0 if is_free_rolled else max(0.0, (entry - stop_px) * shares)

        risk_ps_init = max(0.01, entry - init_stop)
        r_mult = (curr_px - entry) / risk_ps_init
        # 1.35R worst-case stop gap risk on open stops
        gap_loss_pos = open_risk_usd * 1.35

        total_open_risk_usd += open_risk_usd
        total_principal_risk_usd += principal_risk_usd
        total_gap_loss_135r_usd += gap_loss_pos

        sec = d["gics_sector"]
        sector_totals[sec] = sector_totals.get(sec, 0.0) + mkt_val

        weighted_beta_num += mkt_val * beta

        positions_risk.append({
            "position_id": d["position_id"],
            "ticker": t,
            "sector": sec,"peer_group":peer_group(d),
            "shares_held": shares,
            "entry_price": round(entry, 2),
            "current_price": round(curr_px, 2),
            "quote_date": bar["trade_date"] if bar else None,
            "unverified_mark": not bar or bar["trade_date"] != market_date,
            "stop_loss": round(stop_px, 2),
            "market_value": round(mkt_val, 2),
            "weight_pct": round((mkt_val / account_equity) * 100.0, 2),
            "open_risk_usd": round(open_risk_usd, 2),
            "open_risk_pct": round((open_risk_usd / account_equity) * 100.0, 2),
            "principal_risk_usd": round(principal_risk_usd, 2),
            "is_free_rolled": is_free_rolled,
            "r_multiple": round(r_mult, 2),
            "beta": round(beta, 2),
        })

    denom_inv = max(invested_value, 1.0)
    gross_exposure_pct = round((invested_value / account_equity) * 100.0, 2)
    portfolio_beta = round(weighted_beta_num / denom_inv, 2) if invested_value > 0 else 0.0

    port_daily_dollar_std, covariance_days = _portfolio_sigma(conn, positions_risk)
    var_95_usd = round(1.645 * port_daily_dollar_std, 2)
    var_99_usd = round(2.326 * port_daily_dollar_std, 2)
    black_swan_shock_usd = round(max(total_gap_loss_135r_usd, invested_value * 0.05 * max(0.8, portfolio_beta)), 2)

    open_heat_pct = round((total_open_risk_usd / account_equity) * 100.0, 2)
    principal_heat_pct = round((total_principal_risk_usd / account_equity) * 100.0, 2)
    max_heat_pct = float(policy["max_portfolio_heat_pct"])
    remaining_heat_pct = round(max(0.0, max_heat_pct - principal_heat_pct), 2)

    max_sec_pct = float(policy["max_sector_exposure_pct"])
    max_pos_pct = float(policy["max_single_position_pct"])

    sector_exposure = []
    for sec_name, val in sorted(sector_totals.items(), key=lambda x: x[1], reverse=True):
        w_pct = round((val / account_equity) * 100.0, 2)
        sector_exposure.append({
            "sector": sec_name,
            "value_usd": round(val, 2),
            "weight_pct": w_pct,
            "cap_pct": max_sec_pct,
            "breached": w_pct > max_sec_pct,
        })

    pos_breaches = [p["ticker"] for p in positions_risk if p["weight_pct"] > max_pos_pct]
    sec_breaches = [s["sector"] for s in sector_exposure if s["breached"]]

    # Drawdown circuit breaker multiplier
    if current_drawdown_pct >= float(policy["drawdown_halt_pct"]):
        dd_mult = 0.0
        dd_state = "CIRCUIT_BREAKER_HALT"
    elif current_drawdown_pct >= float(policy["drawdown_halve_pct"]):
        dd_mult = 0.5
        dd_state = "DRAWDOWN_HALVED"
    else:
        dd_mult = 1.0
        dd_state = "NORMAL"

    base_tier = float(rm["current_risk_tier"])
    if (not regime["new_entries_allowed"]) or dd_mult == 0.0:
        effective_risk_tier = 0.0
    else:
        effective_risk_tier = round(base_tier * float(regime["risk_multiplier"]) * dd_mult, 5)

    unack_alerts = conn.execute(
        """
        SELECT a.alert_id, a.ticker, a.severity, a.rule_code, a.sell_pct, a.recommended_action
        FROM exit_alerts a
        JOIN portfolio_positions p ON p.position_id = a.position_id
        WHERE p.is_open = 1 AND a.acknowledged = 0
        """
    ).fetchall()
    crit_count = sum(1 for a in unack_alerts if a["severity"] == "CRITICAL")

    if (not regime["new_entries_allowed"]) or dd_mult == 0.0 or crit_count > 0 or principal_heat_pct >= max_heat_pct:
        shield_status = "DEFCON_1_HALT"
    elif dd_mult < 1.0 or regime["regime"] == "VOLATILE_CAUTION" or bool(pos_breaches) or bool(sec_breaches) or principal_heat_pct >= 0.75 * max_heat_pct:
        shield_status = "DEFCON_2_ELEVATED"
    elif len(unack_alerts) > 0:
        shield_status = "DEFCON_3_GUARDED"
    else:
        shield_status = "SHIELD_NOMINAL"

    return {
        "shield_status": shield_status,
        "stress_tests": {"covariance_days":covariance_days,
                         "technology_drop_20pct_usd":round(.2*sum(p["market_value"] for p in positions_risk if p["sector"] in ("Information Technology","Technology")),2),
                         "semiconductor_drop_30pct_usd":round(.3*sum(p["market_value"] for p in positions_risk if p["peer_group"]=="Semiconductors"),2),"sector_drop_15pct_usd":round(.15*max(sector_totals.values(),default=0),2),
                         "largest_name_gap_20pct_usd":round(.2*max((p["market_value"] for p in positions_risk),default=0),2),
                         "unverified_mark_usd":round(sum(p["market_value"] for p in positions_risk if p["unverified_mark"]),2)},
        "account_equity": round(account_equity, 2),
        "peak_equity": round(peak_equity, 2),
        "invested_value": round(invested_value, 2),
        "cash_value": round(max(0.0, account_equity - invested_value), 2),
        "gross_exposure_pct": gross_exposure_pct,
        "current_drawdown_pct": current_drawdown_pct,
        "drawdown_state": dd_state,
        "drawdown_multiplier": dd_mult,
        "policy": {
            "max_portfolio_heat_pct": max_heat_pct,
            "max_single_position_pct": max_pos_pct,
            "max_sector_exposure_pct": max_sec_pct,
            "drawdown_halve_pct": float(policy["drawdown_halve_pct"]),
            "drawdown_halt_pct": float(policy["drawdown_halt_pct"]),
            "regime_override": policy.get("regime_override"),
        },
        "regime": regime,
        "portfolio_heat": {
            "open_risk_usd": round(total_open_risk_usd, 2),
            "open_heat_pct": open_heat_pct,
            "principal_risk_usd": round(total_principal_risk_usd, 2),
            "principal_heat_pct": principal_heat_pct,
            "remaining_heat_pct": remaining_heat_pct,
            "free_rolled_count": free_rolled_count,
            "total_open_positions": len(positions_risk),
        },
        "progressive_ladder": {
            "base_risk_tier": base_tier,
            "base_risk_tier_pct": round(base_tier * 100.0, 2),
            "effective_risk_tier": effective_risk_tier,
            "effective_risk_tier_pct": round(effective_risk_tier * 100.0, 2),
            "consecutive_wins": int(rm["consecutive_wins"]),
            "consecutive_losses": int(rm["consecutive_losses"]),
        },
        "var_and_stress": {
            "portfolio_beta": portfolio_beta,
            "var_95_1d_usd": var_95_usd,
            "var_95_1d_pct": round((var_95_usd / account_equity) * 100.0, 2),
            "var_99_1d_usd": var_99_usd,
            "all_stops_1_0r_usd": round(total_open_risk_usd, 2),
            "overnight_gap_1_35r_usd": round(total_gap_loss_135r_usd, 2),
            "black_swan_shock_usd": black_swan_shock_usd,
            "black_swan_shock_pct": round((black_swan_shock_usd / account_equity) * 100.0, 2),
        },
        "sector_exposure": sector_exposure,
        "position_breaches": pos_breaches,
        "sector_breaches": sec_breaches,
        "critical_alerts_count": crit_count,
        "unacknowledged_alerts_count": len(unack_alerts),
        "positions": positions_risk,
    }


def gatekeep_order(
    conn: sqlite3.Connection,
    ticker: str,
    sector: str,
    entry_price: float,
    stop_loss: float,
    requested_shares: int | None = None,
) -> dict[str, Any]:
    """
    Pre-Trade Order Gatekeeper clamping proposed MM shares sequentially against all 5 risk layers.
    """
    dash = compute_risk_dashboard(conn, live_regime=False)
    eq = float(dash["account_equity"])
    pol = dash["policy"]
    regime = dash["regime"]
    ladder = dash["progressive_ladder"]

    entry = max(0.01, float(entry_price))
    stop = float(stop_loss)
    risk_ps = max(0.01, entry - stop) if entry > stop else max(0.01, entry * 0.08)

    raw_shares = (
        int(requested_shares)
        if (requested_shares is not None and requested_shares > 0)
        else math.floor((eq * float(ladder["base_risk_tier"])) / risk_ps)
    )
    shares = raw_shares
    clamp_reasons: list[str] = []

    # Layer 1 & 4: Macro Regime & Drawdown Halt
    if not regime["new_entries_allowed"]:
        shares = 0
        clamp_reasons.append(f"MACRO_HALT: 宏觀市況處於 {regime['regime']}，禁止開新倉")
    elif dash["drawdown_multiplier"] == 0.0:
        shares = 0
        clamp_reasons.append(f"DD_HALT: 帳戶回撤 {dash['current_drawdown_pct']}% 觸發熔斷線 {pol['drawdown_halt_pct']}%")
    else:
        eff_shares = math.floor((eq * float(ladder["effective_risk_tier"])) / risk_ps)
        if eff_shares < shares:
            shares = eff_shares
            clamp_reasons.append(
                f"REGIME_DD_SCALE: 有效單筆風險調降為 {ladder['effective_risk_tier_pct']}% (限 {eff_shares} 股)"
            )

    # Layer 2: Remaining Portfolio Heat Budget
    rem_heat_usd = (float(dash["portfolio_heat"]["remaining_heat_pct"]) / 100.0) * eq
    heat_cap_shares = max(0, math.floor(rem_heat_usd / risk_ps))
    if heat_cap_shares < shares:
        shares = heat_cap_shares
        clamp_reasons.append(
            f"HEAT_CAP: 剩餘總風險熱度 {dash['portfolio_heat']['remaining_heat_pct']}% 僅容納 {heat_cap_shares} 股"
        )

    # Layer 3a: Single Position Concentration Cap
    existing_ticker_val = sum(p["market_value"] for p in dash["positions"] if p["ticker"] == ticker.upper().strip())
    max_pos_usd = (float(pol["max_single_position_pct"]) / 100.0) * eq
    pos_room_usd = max(0.0, max_pos_usd - existing_ticker_val)
    pos_cap_shares = max(0, math.floor(pos_room_usd / entry))
    if pos_cap_shares < shares:
        shares = pos_cap_shares
        clamp_reasons.append(
            f"POS_CAP: 單一持倉上限 {pol['max_single_position_pct']}% 僅餘 {pos_cap_shares} 股空間"
        )

    # Layer 3b: Sector Exposure Cap
    curr_sec_val = next((s["value_usd"] for s in dash["sector_exposure"] if s["sector"] == sector), 0.0)
    max_sec_usd = (float(pol["max_sector_exposure_pct"]) / 100.0) * eq
    sec_room_usd = max(0.0, max_sec_usd - curr_sec_val)
    stress_room = max(0, dash["account_equity"]*float(pol["max_portfolio_heat_pct"])/100 - curr_sec_val*.15)
    stress_cap = math.floor(stress_room/(entry*.15))
    if stress_cap < shares:
        shares = stress_cap
        clamp_reasons.append(f"SECTOR_STRESS: 行業下跌 15% 的壓力預算限 {shares} 股")
    sec_cap_shares = max(0, math.floor(sec_room_usd / entry))
    if sec_cap_shares < shares:
        shares = sec_cap_shares
        clamp_reasons.append(
            f"SECTOR_CAP: {sector} 行業上限 {pol['max_sector_exposure_pct']}% 僅餘 {sec_cap_shares} 股額度"
        )

    # Layer 1b: Macro Gross Exposure Ceiling
    max_gross_usd = (float(regime["max_gross_exposure_pct"]) / 100.0) * eq
    gross_room_usd = max(0.0, max_gross_usd - float(dash["invested_value"]))
    gross_cap_shares = max(0, math.floor(gross_room_usd / entry))
    if gross_cap_shares < shares:
        shares = gross_cap_shares
        clamp_reasons.append(
            f"GROSS_CAP: 市況總曝險上限 {regime['max_gross_exposure_pct']}% 僅餘 {gross_cap_shares} 股"
        )

    symbol=ticker.strip().upper()
    day=conn.execute("SELECT MAX(trade_date) FROM daily_market_data").fetchone()[0]
    allowed=allowed_symbols(conn,day)
    status=conn.execute("""SELECT v.gate_status,m.days_to_earnings,d.avg_daily_vol_30d_usd
        FROM valuation_and_scores v JOIN daily_market_data d ON v.ticker=d.ticker AND v.as_of_date=d.trade_date
        LEFT JOIN mm_signals m ON m.ticker=v.ticker AND m.as_of_date=v.as_of_date
        WHERE v.ticker=? AND v.as_of_date=?""",(symbol,day)).fetchone()
    if not status or status[0] not in ("PASS","SECTOR_ROUTED") or (allowed is not None and symbol not in allowed):
        shares=0
        clamp_reasons.append("ENTRY_HOLD: 市況、覆蓋率、報價或財務審查未通過")
    elif shares:
        moves=_returns(conn,symbol)
        vol=float(np.std(list(moves.values()),ddof=1)) if len(moves)>=20 else None
        linked=sum(p["market_value"] for p in dash["positions"] if correlated(moves,_returns(conn,p["ticker"])))
        limit=math.floor(min(shares*risk_scale(vol,status[1],linked/eq),.01*(status[2] or 0)/entry))
        if limit<shares:
            shares=max(0,limit)
            clamp_reasons.append(f"EXPOSURE: 波幅、業績期、相關持倉及成交額限制至 {shares} 股")
    added_heat_pct = round(((shares * risk_ps) / eq) * 100.0, 2)
    added_val = shares * entry
    post_trade_heat_pct = round(float(dash["portfolio_heat"]["principal_heat_pct"]) + added_heat_pct, 2)
    post_trade_sector_pct = round(((curr_sec_val + added_val) / eq) * 100.0, 2)
    post_trade_weight_pct = round(((existing_ticker_val + added_val) / eq) * 100.0, 2)

    return {
        "ticker": ticker.upper().strip(),
        "sector": sector,
        "raw_shares": raw_shares,
        "approved_shares": max(0, shares),
        "approved": shares > 0,
        "clamped": shares < raw_shares,
        "clamp_reasons": clamp_reasons,
        "added_risk_pct": added_heat_pct,
        "post_trade_heat_pct": post_trade_heat_pct,
        "post_trade_sector_pct": post_trade_sector_pct,
        "post_trade_weight_pct": post_trade_weight_pct,
    }


def _record_closed_trade_tier(conn: sqlite3.Connection, ticker: str, realized_r: float) -> None:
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
        "closed_date": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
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


def execute_auto_derisk(conn: sqlite3.Connection) -> dict[str, Any]:
    """
    One-click institutional defense:
      1. Liquidate all open positions with unacknowledged CRITICAL full-exit alerts.
      2. Promote any open >= +1.5R winners not yet protected to Breakeven Free-Roll (+0.2% buffer).
    """
    before = compute_risk_dashboard(conn, live_regime=False)
    heat_before = float(before["portfolio_heat"]["open_heat_pct"])

    crit_rows = conn.execute(
        """
        SELECT a.alert_id, a.position_id, a.rule_code, a.sell_pct,
               p.ticker, p.avg_cost_basis, p.initial_stop_loss, p.current_stop_loss
        FROM exit_alerts a
        JOIN portfolio_positions p ON p.position_id = a.position_id
        WHERE p.is_open = 1 AND a.acknowledged = 0 AND a.severity = 'CRITICAL' AND a.sell_pct >= 1.0
        """
    ).fetchall()

    closed_tickers: list[str] = []
    seen_pos: set[int] = set()
    now_date = datetime.now(timezone.utc).strftime("%Y-%m-%d")

    for cr in crit_rows:
        pid = int(cr["position_id"])
        if pid in seen_pos:
            continue
        seen_pos.add(pid)
        t = cr["ticker"]
        bar_row = conn.execute(
            "SELECT close_price FROM daily_market_data WHERE ticker = ? ORDER BY trade_date DESC LIMIT 1",
            (t,),
        ).fetchone()
        curr_px = float(bar_row["close_price"]) if bar_row else float(cr["avg_cost_basis"])
        entry = float(cr["avg_cost_basis"])
        init_stop = float(cr["initial_stop_loss"] or entry * 0.92)
        risk_ps = max(0.01, entry - init_stop)
        realized_r = round((curr_px - entry) / risk_ps, 3)

        _record_closed_trade_tier(conn, t, realized_r)
        conn.execute(
            """
            UPDATE portfolio_positions
            SET shares_held = 0, is_open = 0, closed_date = ?, close_reason = ?, realized_r_multiple = ?
            WHERE position_id = ?
            """,
            (now_date, f"AUTO_DERISK_{cr['rule_code']}", realized_r, pid),
        )
        conn.execute("UPDATE exit_alerts SET acknowledged = 1 WHERE position_id = ?", (pid,))
        closed_tickers.append(t)

    # Upgrade >= 1.5R winners to Breakeven Free-Roll
    breakeven_upgraded: list[str] = []
    open_after = conn.execute("SELECT * FROM portfolio_positions WHERE is_open = 1").fetchall()
    for p in open_after:
        t = p["ticker"]
        entry = float(p["avg_cost_basis"])
        init_stop = float(p["initial_stop_loss"] or entry * 0.92)
        curr_stop = float(p["current_stop_loss"] or init_stop)
        bar_row = conn.execute(
            "SELECT close_price FROM daily_market_data WHERE ticker = ? ORDER BY trade_date DESC LIMIT 1",
            (t,),
        ).fetchone()
        curr_px = float(bar_row["close_price"]) if bar_row else entry
        r_mult = (curr_px - entry) / max(0.01, entry - init_stop)
        if r_mult >= 1.5 and (p["free_roll_active"] == 0 or curr_stop < entry):
            be_stop = max(curr_stop, round(entry * 1.002, 2))
            conn.execute(
                "UPDATE portfolio_positions SET current_stop_loss = ?, free_roll_active = 1 WHERE position_id = ?",
                (be_stop, p["position_id"]),
            )
            breakeven_upgraded.append(t)

    after = compute_risk_dashboard(conn, live_regime=False)
    heat_after = float(after["portfolio_heat"]["open_heat_pct"])

    return {
        "closed_tickers": closed_tickers,
        "breakeven_upgraded_tickers": breakeven_upgraded,
        "heat_before_pct": heat_before,
        "heat_after_pct": heat_after,
        "risk_dashboard": after,
    }
