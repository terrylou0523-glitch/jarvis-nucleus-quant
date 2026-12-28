"""Replay dated, published observations. No historical signal is inferred from today's members."""

import math
from datetime import datetime, time
from zoneinfo import ZoneInfo
from app.trader_lab import BLENDS, EXPERIMENTS, number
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


def exposure(mode, prior):
    if mode not in BLENDS:
        return 1.0
    if mode == "BLEND_FIXED":
        return 0.875
    if mode == "BLEND_FULL":
        return 1.0
    trend = prior.get("trend10")
    if not trend or trend.get("above") is None:
        return None
    return 1.0 if trend["above"] else (0.5 if mode == "BLEND_HALF" else 0.0)


# Keep a small execution margin after a bear rebalance, but do not trim again
# until the actual opening weight exceeds the hard limit.
BEAR_LIMIT = 0.25
BEAR_BUFFER = 0.0025


def _defensive_trims(holdings, bars, frozen, execution, sales, cash, limit, cost_bps):
    """Merge opening trims with planned exits. Return names unavailable for sale.

    Value any quarantined holdings at the last mark. They consume capacity but
    never receive a synthetic fill. No current-session low or close is used.
    """
    blocked = []
    available = {}
    locked_mv = tradable_mv = fees = 0.0
    nav = cash
    max_cost = 0.0
    for t, h in holdings.items():
        bar = bars.get(t, {})
        op = bar.get("open")
        verified = t not in frozen and not bar.get("hold") and number(op) and op > 0
        price = op if verified else h["mark"]
        nav += h["qty"] * price
        planned = sales.get(t, (0, None))[0]
        if planned:
            gross = price * planned
            fees += gross * trading_cost(h, gross, cost_bps)
        left = h["qty"] - planned
        if not left:
            continue
        if not verified or execution.get(t, {}).get("trade_hold"):
            blocked.append(t)
            locked_mv += left * price
            continue
        tradable_mv += left * price
        available[t] = left
        max_cost = max(max_cost, trading_cost(h, h["qty"] * price, cost_bps))

    if tradable_mv and locked_mv + tradable_mv > limit * (nav - fees):
        # Costs are monotone in order size. Bound the cost of a merged order
        # using the largest full-position rate. For a sale S, require
        # gross - S <= target * (NAV - fees - max_cost * S).
        target = max(0, limit - BEAR_BUFFER)
        for t in available:
            if t in sales:
                h = holdings[t]
                gross = bars[t]["open"] * sales[t][0]
                fees += gross * (max_cost - trading_cost(h, gross, cost_bps))
        excess = (locked_mv + tradable_mv - target * (nav - fees)) / (
            1 - target * max_cost
        )
        keep = max(0, 1 - excess / tradable_mv)
        for t, left in available.items():
            retained = math.floor(left * keep)
            sales[t] = (holdings[t]["qty"] - retained, "BEAR_GROSS_LIMIT")
    return blocked


def replay(observations, mode, cost_bps=10, capital=100000.0, *, marks=None):
    cash = peak = equity = reporting_peak = capital
    holdings, ledger, closed, curve, rejected = {}, [], [], [], []
    pending = None
    tier = 0.01
    max_dd = 0.0
    dividends = reductions = bill_income = 0.0
    # Only the part explicitly moved out of equities accrues short-bill carry.
    bill_position = None
    bill_sessions = 0
    unavailable = []
    actions = []
    frozen = set()
    missing_marks = []
    for obs in observations:
        day, bars = obs["date"], obs["bars"]
        opening = datetime.combine(datetime.fromisoformat(day).date(), time(9, 30), ET)

        if bill_position:
            principal, discount, placed = bill_position
            length = (opening.date() - placed).days
            if 0 < length <= 7:
                # 13-week annual bank discount to holding-period return on purchase price.
                interest = principal * discount * length / (360 - 91 * discount)
                cash += interest
                equity += interest
                bill_income += interest
                bill_sessions += 1
            else:
                unavailable.append(day)
            bill_position = None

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
                if h.get("pivot"):
                    h["pivot"] /= ratio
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
            routed = pending.get("version", 2) >= 4
            verified = pending.get("regime_verified", True) and pending.get(
                "market_side"
            ) in ("BEAR", "BULL")
            bear = routed and verified and pending["market_side"] == "BEAR"
            limit = pending.get("gross_limit", 1)
            risk_multiplier = pending.get("risk_multiplier", 1)
            if bear:
                limit = min(limit, BEAR_LIMIT)
                risk_multiplier = min(risk_multiplier, 0.5)
            fraction = exposure(mode, pending)
            active = pending.get("ready", True) and mode in pending["targets"]
            if (
                (routed and not verified)
                or fraction is None
                or (mode in BLENDS and not pending.get("blend_ready", True))
            ):
                unavailable.append(day)
                active = False
            can_buy = (
                active
                and pending.get("allow_entries", True)
                and bool(fraction)
                and mode not in pending.get("retired", [])
            )
            # Only the next observed opening can use a frozen signal.
            if mode == "VCP_STAGED":
                for t, h in holdings.items():
                    if (
                        h.get("pivot")
                        and t in pending.get("scored", [])
                        and h["mark_date"] == pending["date"]
                    ):
                        if (
                            h["mark"] >= h["pivot"]
                            and h["mark"] >= h["entry"] * 1.03
                            and not h.get("added")
                        ):
                            info = pending.get("execution", {}).get(t)
                            if info:
                                wanted[t] = dict(
                                    info,
                                    ticker=t,
                                    sector=h["sector"],
                                    stop=h["stop"],
                                    pivot=h["pivot"],
                                )
            for t, h in holdings.items():
                info = pending.get("execution", {}).get(t, {})
                for k in (
                    "cost_spread",
                    "stress_spread",
                    "dollar_volume",
                    "volatility",
                ):
                    if k in info:
                        h[k] = info[k]

            sales = {}
            for sym in holdings:
                b, h = bars.get(sym, {}), holdings[sym]
                op = b.get("open")
                if sym in frozen or not op or b.get("hold"):
                    continue
                failed = (
                    mode == "VCP_STAGED"
                    and h["mark_date"] == pending["date"]
                    and h.get("pivot")
                    and h["mark"] < h["pivot"]
                )
                dropped = (
                    active
                    and sym not in wanted
                    and sym in pending.get("scored", [])
                    and mode not in ("VCP_STAGED", "BREAKOUT_55")
                    and not pending.get("execution", {}).get(sym, {}).get("trade_hold")
                )
                channel_exit = mode == "BREAKOUT_55" and pending.get(
                    "execution", {}
                ).get(sym, {}).get("exit20")
                reason = (
                    "OPEN_GAP"
                    if op <= h["stop"]
                    else "FAILED_BREAKOUT"
                    if failed
                    else "LOW_20"
                    if channel_exit
                    else "OPEN_REBALANCE"
                    if dropped
                    else None
                )
                sell = h["qty"] if reason else 0
                if (
                    not sell
                    and active
                    and mode in BLENDS
                    and fraction < h.get("fraction", 1)
                ):
                    sell = h["qty"] - math.floor(h["qty"] * fraction / h["fraction"])
                    reason = "TREND_REDUCTION"
                if sell:
                    sales[sym] = (sell, reason)
            if bear:
                blocked = _defensive_trims(
                    holdings,
                    bars,
                    frozen,
                    pending.get("execution", {}),
                    sales,
                    cash,
                    limit,
                    cost_bps,
                )
                for sym in blocked:
                    rejected.append([day, sym, "BEAR_HOLD_UNTRADEABLE"])
                if blocked or any(
                    reason == "BEAR_GROSS_LIMIT" for _, reason in sales.values()
                ):
                    can_buy = False
            for sym, (sell, reason) in sales.items():
                op, h = bars[sym]["open"], holdings[sym]
                px = op * (1 - trading_cost(h, op * sell, cost_bps))
                cash += px * sell
                pnl = (px - h["entry"]) * sell
                h["qty"] -= sell
                if h["qty"] > 0:
                    if reason == "TREND_REDUCTION" or (
                        active and fraction < h["fraction"]
                    ):
                        h["fraction"] = fraction
                    h["booked"] = h.get("booked", 0) + pnl
                    reductions += pnl
                    action = "SELL_TRIM"
                else:
                    closed.append(pnl + h.get("booked", 0))
                    reductions -= h.get("booked", 0)
                    action = "SELL_EXIT"
                    del holdings[sym]
                record(
                    sym, action, sell, px, reason, pending["captured_at"], round(pnl, 2)
                )
            for sym, r in wanted.items():
                prev = holdings.get(sym)
                if (
                    not can_buy
                    or sym in frozen
                    or any(
                        t["ticker"] == sym
                        and t["trade_date"] == day
                        and t["action"] == "SELL_EXIT"
                        for t in ledger[-12:]
                    )
                ):
                    continue
                if r.get("trade_hold"):
                    rejected.append([day, sym, "UNVERIFIED_LIQUIDITY"])
                    continue
                if bear and not r.get("defensive_ok"):
                    rejected.append([day, sym, "BEAR_FILTER"])
                    continue
                if prev:
                    if mode == "VCP_STAGED":
                        if (
                            prev.get("added")
                            or prev["mark_date"] != pending["date"]
                            or prev["mark"] < prev["entry"] * 1.03
                        ):
                            continue
                    elif mode not in BLENDS or fraction <= prev["fraction"]:
                        continue
                elif mode == "VCP_STAGED" and not r.get("confirmed"):
                    continue
                b = bars.get(sym, {})
                op = b.get("open")
                if (
                    not op
                    or b.get("hold")
                    or b.get("split")
                    or (not prev and len(holdings) >= 6)
                ):
                    rejected.append([day, sym, "MISSING_OR_QUARANTINED_OPEN_OR_FULL"])
                    continue
                if mode == "VCP_STAGED" and (
                    op < r["pivot"] or (prev and op <= prev["entry"])
                ):
                    rejected.append([day, sym, "FAILED_AT_OPEN"])
                    continue
                px = op * (1 + trading_cost(r, min(cash, equity / 6), cost_bps))
                risk = max(px * 0.04, px - r["stop"]) if r.get("stop") else px * 0.08
                if prev:
                    risk = max(px * 0.04, px - prev["stop"])
                if r.get("stop") and op <= r["stop"]:
                    rejected.append([day, sym, "GAP_BELOW_SIGNAL_STOP"])
                    continue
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
                    if t != sym
                    and (
                        correlated(histories.get(sym, {}), histories.get(t, {}))
                        or (
                            r.get("peer_group") not in (None, "Unknown", "")
                            and r["peer_group"] == h.get("peer_group")
                        )
                    )
                )
                dd = 1 - equity / peak
                drawdown_scale = 0 if dd >= 0.08 else (0.5 if dd >= 0.05 else 1)
                scale = (
                    risk_scale(r.get("volatility"), r.get("dte"), linked / equity)
                    * drawdown_scale
                    * risk_multiplier
                )
                if (
                    pending.get("version", 2) >= 3
                    and linked / equity >= 0.10
                    and (r.get("shock_return") or 0) <= -0.04
                ):
                    scale *= 0.5

                def opening_value(t, h):
                    live = bars.get(t, {})
                    return h["qty"] * (
                        (live.get("open") if not live.get("hold") else None)
                        or h["mark"]
                    )

                invested_open = sum(opening_value(t, h) for t, h in holdings.items())
                # Recompute NAV after gaps, exits and opening fees. Using the
                # cost-inclusive fill price for sizing also reserves buy fees.
                gross_budget = (
                    (cash + invested_open) * max(0, limit - BEAR_BUFFER)
                    if bear
                    else equity * limit
                )
                sector_mv = sum(
                    opening_value(t, h)
                    for t, h in holdings.items()
                    if h["sector"] == r["sector"]
                )
                size = (
                    fraction if mode in BLENDS else (0.5 if mode == "VCP_STAGED" else 1)
                )
                add_budget = (
                    (fraction - prev["fraction"]) if prev and mode in BLENDS else size
                )
                existing = prev["qty"] if prev else 0
                qty = math.floor(
                    min(
                        cash / px,
                        equity * tier * scale * add_budget / risk,
                        (gross_budget - invested_open) / px,
                        (r.get("dollar_volume") or equity * 100) * 0.01 / px,
                        (equity * 0.06 - heat) / risk,
                        equity * (size if mode in BLENDS else 1) / 6 / px - existing,
                        equity * add_budget / 6 / px,
                        (equity * 0.35 - sector_mv) / px,
                    )
                )
                if qty <= 0:
                    rejected.append([day, sym, "CASH_OR_RISK_LIMIT"])
                    continue
                cash -= qty * px
                if prev:
                    prev["entry"] = (prev["qty"] * prev["entry"] + qty * px) / (
                        prev["qty"] + qty
                    )
                    prev.update(qty=prev["qty"] + qty, added=True, fraction=fraction)
                    record(
                        sym,
                        "BUY_ADD",
                        qty,
                        px,
                        "FOLLOW_THROUGH" if mode == "VCP_STAGED" else "TREND_RESTORE",
                        pending["captured_at"],
                    )
                    continue
                holdings[sym] = dict(
                    fraction=fraction,
                    pivot=r.get("pivot"),
                    peer_group=r.get("peer_group"),
                    cost_spread=r.get("cost_spread"),
                    stress_spread=r.get("stress_spread"),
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
            if active and mode in BLENDS and fraction < 1:
                bill = pending.get("bill") or {}
                discount = bill.get("discount_pct")
                principal = min(cash, equity * (1 - fraction))
                if (
                    number(discount)
                    and 0 <= discount < 30
                    and bill.get("date") == pending["date"]
                ):
                    if principal > 0:
                        bill_position = (principal, discount / 100, opening.date())
                else:
                    # Keep cash when the previous session lacks an authenticated yield.
                    unavailable.append(day)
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
                closed.append(pnl + h.get("booked", 0))
                reductions -= h.get("booked", 0)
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
        # Preserve the original execution NAV and all frozen inputs. A valuation
        # repair must not become a stop, a fill, or change later position sizing.
        invested = sum(h["qty"] * h["mark"] for h in holdings.values())
        equity = cash + invested
        peak = max(peak, equity)
        reported = holdings.copy()
        for sym, h in holdings.items():
            bar = bars.get(sym, {})
            if h["mark_date"] == day and bar.get("close") and not bar.get("hold"):
                continue
            price = marks(obs, sym) if marks and sym not in frozen and sym not in bars else None
            if price is None:
                missing_marks.append([day, sym])
            else:
                reported[sym] = dict(h, mark=price, mark_date=day)
        reported_value = sum(h["qty"] * h["mark"] for h in reported.values())
        nav = cash + reported_value
        reporting_peak = max(reporting_peak, nav)
        max_dd = max(max_dd, 100 * (1 - nav / reporting_peak))
        curve.append([day, round(nav, 2)])
        pending = obs
    holdings, invested, equity = reported, reported_value, nav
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
            current_r_multiple=(h["mark"] - h["entry"])
            / max(0.0001, h["entry"] - h["stop"]),
            free_roll_active=False,
            partial_sold_2r=False,
            entry_reason="PRIOR_PUBLISHED_SIGNAL",
        )
        for s, h in holdings.items()
    ]
    return dict(
        strategy_mode=mode,
        version="forward-v4"
        if observations[-1].get("version", 2) >= 4
        else "forward-v3"
        if observations[-1].get("version", 2) >= 3
        else "forward-v2",
        unavailable_sessions=unavailable,
        sample_pending=mode in EXPERIMENTS
        and not any(mode in obs["targets"] for obs in observations),
        failed_breakouts=sum(t["reason"] == "FAILED_BREAKOUT" for t in ledger),
        additions=sum(t["action"] == "BUY_ADD" for t in ledger),
        longest_losing_streak=max(
            (
                len(group)
                for group in "".join("L" if p < 0 else "W" for p in closed).split("W")
            ),
            default=0,
        ),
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
        bill_income_usd=round(bill_income, 2),
        bill_sessions=bill_sessions,
        realized_pnl_usd=round(sum(closed) + reductions + dividends + bill_income, 2),
        unrealized_pnl_usd=round(
            equity - capital - sum(closed) - reductions - dividends - bill_income, 2
        ),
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
