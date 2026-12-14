"""Replay dated, published observations. No historical signal is inferred from today's members."""

import math
from datetime import datetime, time
from zoneinfo import ZoneInfo
from app.research_signals import (
    STRATEGIES,
    research_picks,
    correlated,
    risk_scale,
    trading_cost,
)

ET = ZoneInfo("America/New_York")
MODES = (
    "RESONANCE",
    "VALUE",
    "MM_VCP",
    "VALUE_MOMENTUM",
    "MOM_12_2",
    "MM_FIXED_1PCT",
    *STRATEGIES,
)


def ranked_candidates(rows, mode):
    usable = [
        r
        for r in rows
        if r["gate"] in {"PASS", "SECTOR_ROUTED"}
        and not r.get("quote_hold")
        and not r.get("financial_hold")
        and not r.get("supplement")
    ]
    value = sorted(
        (
            r
            for r in usable
            if r.get("research_action", r["action"]) in {"STRONG_BUY", "ACTIONABLE_BUY"}
        ),
        key=lambda r: (-r["total_score"], r["ticker"]),
    )
    momentum = sorted(
        (r for r in usable if r["st2"] and r["vcp_p"]),
        key=lambda r: (-r["rs"], r["ticker"]),
    )
    if mode in STRATEGIES:
        picks = research_picks(usable, mode)
    elif mode == "VALUE_MOMENTUM":
        # Three equally budgeted slots in each sleeve; overlapping picks use a single slot.
        picks = [
            r
            for pair in zip(value[:3] + [None] * 3, momentum[:3] + [None] * 3)
            for r in pair
            if r
        ]
    elif mode == "VALUE":
        picks = value
    elif mode == "MOM_12_2":
        picks = sorted(
            (r for r in usable if r.get("mom_12_2") is not None),
            key=lambda r: (-r["mom_12_2"], r["ticker"]),
        )
    elif mode == "RESONANCE":
        picks = sorted(
            (
                r
                for r in usable
                if r.get("research_quad", r["quad"]) == "PRIME_RESONANCE"
            ),
            key=lambda r: (-r["res_score"], r["ticker"]),
        )
    else:
        picks = momentum
    return list({r["ticker"]: r for r in picks}.values())[:6]


def replay(observations, mode, cost_bps=10, capital=100000.0):
    cash = peak = equity = capital
    holdings, ledger, closed, curve, rejected = {}, [], [], [], []
    pending = None
    tier = 0.01
    max_dd = 0.0
    dividends = 0.0
    actions = []
    frozen = set()
    missing_marks = []
    for obs in observations:
        day, bars = obs["date"], obs["bars"]
        opening = datetime.combine(datetime.fromisoformat(day).date(), time(9, 30), ET)

        for sym, h in holdings.items():
            b = bars.get(sym, {})
            if sym in frozen:
                continue
            if b.get("split"):
                ratio = b["split"]
                if ratio <= 0 or b.get("hold"):
                    frozen.add(sym)
                    rejected.append([day, sym, "UNVERIFIED_SPLIT"])
                    continue
                h["qty"] *= ratio
                for k in ["entry", "stop", "mark"]:
                    h[k] /= ratio
                actions.append([day, sym, "SPLIT", ratio])
            elif b.get("open") and h["mark"] and abs(b["open"] / h["mark"] - 1) > 0.45:
                frozen.add(sym)
                rejected.append([day, sym, "POSSIBLE_CORPORATE_ACTION"])
                continue
            if b.get("dividend") and not b.get("hold"):
                credit = h["qty"] * b["dividend"]
                cash += credit
                dividends += credit
                actions.append([day, sym, "DIVIDEND", credit])

        def record(symbol, action, qty, px, reason, signal, pnl=None):
            ledger.append(
                dict(
                    ticker=symbol,
                    action=action,
                    trade_date=day,
                    signal_time=signal,
                    shares=qty,
                    fill_price=round(px, 4),
                    notional_usd=round(px * qty, 2),
                    pnl_usd=pnl,
                    cash_after=round(cash, 2),
                    reason=reason,
                    strategy_mode=mode,
                    realized_r=None,
                )
            )

        if pending and datetime.fromisoformat(pending["captured_at"]) < opening:
            wanted = {r["ticker"]: r for r in pending["targets"].get(mode, [])}
            for sym in list(holdings):
                b, h = bars.get(sym, {}), holdings[sym]
                op = b.get("open")
                if sym in frozen or not op or b.get("hold"):
                    continue
                if (
                    pending.get("ready", True)
                    and mode in pending["targets"]
                    and sym not in wanted
                    and sym in pending.get("scored", [])
                ) or op <= h["stop"]:
                    px = op * (1 - trading_cost(h, op * h["qty"], cost_bps))
                    cash += px * h["qty"]
                    pnl = (px - h["entry"]) * h["qty"]
                    closed.append(pnl)
                    record(
                        sym,
                        "SELL_EXIT",
                        h["qty"],
                        px,
                        "OPEN_REBALANCE_OR_GAP",
                        pending["captured_at"],
                        round(pnl, 2),
                    )
                    del holdings[sym]
            for sym, r in wanted.items():
                if (
                    sym in holdings
                    or not pending.get("ready", True)
                    or not pending.get("allow_entries", True)
                ):
                    continue
                b = bars.get(sym, {})
                op = b.get("open")
                if not op or b.get("hold") or b.get("split") or len(holdings) >= 6:
                    rejected.append([day, sym, "MISSING_OR_QUARANTINED_OPEN_OR_FULL"])
                    continue
                px = op * (1 + trading_cost(r, min(cash, equity / 6), cost_bps))
                risk = max(px * 0.04, px - r["stop"]) if r.get("stop") else px * 0.08
                if r.get("stop") and op <= r["stop"]:
                    rejected.append([day, sym, "GAP_BELOW_SIGNAL_STOP"])
                    continue
                sector_mv = sum(
                    h["qty"] * h["mark"]
                    for h in holdings.values()
                    if h["sector"] == r["sector"]
                )
                heat = sum(
                    h["qty"] * max(0, h["entry"] - h["stop"]) for h in holdings.values()
                )
                tier = (
                    0.01
                    if mode == "MM_FIXED_1PCT" or len(closed) < 2
                    else (0.005 if max(closed[-2:]) < 0 else 0.01)
                )
                histories = pending.get("returns", {})
                linked = sum(
                    h["qty"] * h["mark"]
                    for t, h in holdings.items()
                    if correlated(histories.get(sym, {}), histories.get(t, {}))
                )
                dd = 1 - equity / peak
                drawdown_scale = 0 if dd >= 0.08 else (0.5 if dd >= 0.05 else 1)
                scale = (
                    risk_scale(r.get("volatility"), r.get("dte"), linked / equity)
                    * drawdown_scale
                    * pending.get("risk_multiplier", 1)
                )
                invested_open = sum(h["qty"] * h["mark"] for h in holdings.values())
                qty = math.floor(
                    min(
                        cash / px,
                        equity * tier * scale / risk,
                        (equity * pending.get("gross_limit", 1) - invested_open) / px,
                        (r.get("dollar_volume") or equity * 100) * 0.01 / px,
                        (equity * 0.06 - heat) / risk,
                        equity / 6 / px,
                        (equity * 0.35 - sector_mv) / px,
                    )
                )
                if qty <= 0:
                    rejected.append([day, sym, "CASH_OR_RISK_LIMIT"])
                    continue
                cash -= qty * px
                holdings[sym] = dict(
                    qty=qty,
                    entry=px,
                    dollar_volume=r.get("dollar_volume"),
                    volatility=r.get("volatility"),
                    spread_bps=r.get("spread_bps"),
                    mark=px,
                    stop=px - risk,
                    date=day,
                    sector=r["sector"],
                    mark_date=day,
                )
                record(
                    sym,
                    "BUY",
                    qty,
                    px,
                    "PRIOR_PUBLISHED_SIGNAL",
                    pending["captured_at"],
                )
        for sym, h in list(holdings.items()):
            b = bars.get(sym, {})
            if sym in frozen or b.get("hold"):
                continue
            if b.get("low") and b.get("open") and b["low"] <= h["stop"]:
                px = min(b["open"], h["stop"]) * (
                    1 - trading_cost(h, b["open"] * h["qty"], cost_bps)
                )
                cash += px * h["qty"]
                pnl = (px - h["entry"]) * h["qty"]
                closed.append(pnl)
                record(
                    sym,
                    "SELL_EXIT",
                    h["qty"],
                    px,
                    "HARD_STOP",
                    h["date"],
                    round(pnl, 2),
                )
                del holdings[sym]
            elif b.get("close"):
                h.update(mark=b["close"], mark_date=day)
        # Preserve a gap even if the position is repriced or sold later.
        missing_marks.extend([day,sym] for sym,h in holdings.items()
                             if h["mark_date"]!=day or not bars.get(sym,{}).get("close")
                             or bars.get(sym,{}).get("hold"))
        invested = sum(h["qty"] * h["mark"] for h in holdings.values())
        equity = cash + invested
        peak = max(peak, equity)
        max_dd = max(max_dd, 100 * (1 - equity / peak))
        curve.append([day, round(equity, 2)])
        pending = obs
    wins = sum(x for x in closed if x > 0)
    losses = -sum(x for x in closed if x < 0)
    positions = [
        dict(
            ticker=s,
            company_name=s,
            gics_sector=h["sector"],
            entry_date=h["date"],
            entry_price=h["entry"],
            shares_initial=h["qty"],
            shares_held=h["qty"],
            initial_stop=h["stop"],
            current_stop=h["stop"],
            current_price=h["mark"],
            market_value=h["qty"] * h["mark"],
            mark_date=h["mark_date"],
            unrealized_pnl_pct=100 * (h["mark"] / h["entry"] - 1),
            unrealized_pnl_usd=h["qty"] * (h["mark"] - h["entry"]),
            weight_pct=100 * h["qty"] * h["mark"] / equity,
            current_r_multiple=(h["mark"] - h["entry"]) / (h["entry"] - h["stop"]),
            free_roll_active=False,
            partial_sold_2r=False,
            entry_reason="PRIOR_PUBLISHED_SIGNAL",
        )
        for s, h in holdings.items()
    ]
    return dict(
        strategy_mode=mode,
        version="forward-v2",
        start_date=curve[0][0],
        as_of_date=curve[-1][0],
        sessions=len(curve),
        initial_capital=capital,
        cash_balance=round(cash, 2),
        equity_mtm=round(equity, 2),
        invested_value=round(equity - cash, 2),
        total_return_pct=round((equity / capital - 1) * 100, 3),
        corporate_actions=actions,
        dividends_usd=round(dividends, 2),
        realized_pnl_usd=round(sum(closed) + dividends, 2),
        unrealized_pnl_usd=round(equity - capital - sum(closed) - dividends, 2),
        max_drawdown_pct=round(max_dd, 3),
        win_rate_pct=round(100 * sum(x > 0 for x in closed) / len(closed), 1)
        if closed
        else None,
        profit_factor=round(wins / losses, 2) if losses else None,
        closed_count=len(closed),
        missing_marks=missing_marks,
        current_risk_tier_pct=tier * 100,
        open_positions=positions,
        trade_ledger=ledger[::-1],
        curve_pts=curve,
        rejected=rejected,
    )
