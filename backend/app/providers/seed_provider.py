from __future__ import annotations

import math
import sqlite3
from datetime import datetime, timedelta
from typing import Any

import numpy as np

from app.db import compute_available_date


def _trading_dates(end_date: str = "2026-12-09", n_days: int = 320) -> list[str]:
    """Generate `n_days` weekday trading dates ending on or before `end_date`."""
    dt = datetime.strptime(end_date, "%Y-%m-%d")
    dates: list[str] = []
    while len(dates) < n_days:
        if dt.weekday() < 5:
            dates.append(dt.strftime("%Y-%m-%d"))
        dt -= timedelta(days=1)
    dates.reverse()
    return dates


def _generate_vcp_bars(
    dates: list[str],
    start_px: float,
    pivot_px: float,
    waves: tuple[float, float, float] = (0.20, 0.105, 0.045),
    base_vol: int = 1_400_000,
    seed: int = 1,
    breakout_last_bar: bool = False,
    days_to_earnings: int | None = 35,
) -> list[dict[str, Any]]:
    """
    Generate 320 bars: strong Stage-2 uptrend (bars 0..244) followed by a clean 75-day
    3-wave VCP contraction (bars 245..319) with contracting ATR, VDU, and BBW squeeze.
    """
    rng = np.random.default_rng(seed)
    n = len(dates)
    base_start_idx = n - 75
    closes = np.zeros(n)
    highs = np.zeros(n)
    lows = np.zeros(n)
    opens = np.zeros(n)
    vols = np.zeros(n, dtype=int)

    # Phase 1: Stage-2 steady uptrend (bars 0 .. base_start_idx-1)
    for i in range(base_start_idx):
        frac = i / max(1, base_start_idx - 1)
        trend = start_px * ((pivot_px / start_px) ** frac)
        wave = 1.0 + 0.018 * math.sin(i * 0.16) + rng.normal(0.0, 0.008)
        c = max(1.0, trend * wave)
        spread = c * float(rng.uniform(0.015, 0.028))
        o = c * (1.0 + float(rng.uniform(-0.008, 0.008)))
        h = max(o, c) + spread * 0.55
        l = min(o, c) - spread * 0.55
        opens[i], highs[i], lows[i], closes[i] = o, h, l, c
        vols[i] = int(base_vol * rng.uniform(0.95, 1.45))

    # Phase 2: 75-day 3-wave VCP (segments of 25 bars each)
    # Build smooth V-shaped swings inside each 25-bar segment so both 25d slices and argrelextrema(order=4) catch them
    seg_peaks = [pivot_px, pivot_px * 0.996, pivot_px * 0.999]
    vol_mults = [1.05, 0.72, 0.42]
    atr_mults = [0.022, 0.013, 0.007]

    for seg_idx in range(3):
        s_start = base_start_idx + seg_idx * 25
        pk = seg_peaks[seg_idx]
        depth = waves[seg_idx]
        tr = pk * (1.0 - depth)
        for j in range(25):
            idx = s_start + j
            # Peak at j=2, trough at j=12, recovery peak at j=24
            if j <= 2:
                c = pk * (0.988 + 0.006 * j)
            elif j <= 12:
                u = (j - 2) / 10.0
                c = pk - (pk - tr) * math.sin(u * math.pi / 2.0)
            else:
                u = (j - 12) / 12.0
                c = tr + (pk * 0.995 - tr) * math.sin(u * math.pi / 2.0)

            sp = c * atr_mults[seg_idx]
            h = c + sp * 0.45
            l = c - sp * 0.45
            if j == 2:
                h = pk
            if j == 12:
                l = tr
            o = c * (1.0 + float(rng.uniform(-0.002, 0.002)))
            opens[idx], highs[idx], lows[idx], closes[idx] = o, max(o, c, h), min(o, c, l), c
            vols[idx] = int(base_vol * vol_mults[seg_idx] * rng.uniform(0.85, 1.12))

    # Optional final-bar breakout right at pivot
    if breakout_last_bar:
        opens[-1] = round(pivot_px * 0.996, 2)
        closes[-1] = round(pivot_px * 1.008, 2)
        highs[-1] = round(pivot_px * 1.012, 2)
        lows[-1] = round(pivot_px * 0.992, 2)
        vols[-1] = int(base_vol * 1.45)

    bars = []
    for i, dt in enumerate(dates):
        bars.append({
            "trade_date": dt,
            "open_price": round(float(opens[i]), 2),
            "high_price": round(float(highs[i]), 2),
            "low_price": round(float(lows[i]), 2),
            "close_price": round(float(closes[i]), 2),
            "adj_close": round(float(closes[i]), 2),
            "volume": int(vols[i]),
            "days_to_earnings": days_to_earnings if i >= n - 5 else None,
        })
    return bars


def _generate_trend_bars(
    dates: list[str],
    start_px: float,
    end_px: float,
    vol_daily_pct: float = 0.015,
    base_vol: int = 1_200_000,
    seed: int = 10,
    gap_down_last_days: int = 0,
    days_to_earnings: int | None = 42,
) -> list[dict[str, Any]]:
    """Generate steady uptrend, sideways, or downtrend OHLCV bars."""
    rng = np.random.default_rng(seed)
    n = len(dates)
    bars: list[dict[str, Any]] = []
    px = start_px
    drift = (end_px / max(start_px, 0.1)) ** (1.0 / max(1, n - 1)) - 1.0

    for i, dt in enumerate(dates):
        if gap_down_last_days > 0 and i >= n - gap_down_last_days:
            # Sharp gap down at open simulating delisting / distress event
            o = px * 0.84
            c = o * 0.93
            h = o * 1.01
            l = c * 0.96
            v = int(base_vol * 2.8)
            px = c
        else:
            shock = float(rng.normal(drift, vol_daily_pct))
            o = px * (1.0 + float(rng.normal(0.0, vol_daily_pct * 0.3)))
            c = max(0.5, px * (1.0 + shock))
            sp = max(abs(c - o), c * vol_daily_pct * 0.8)
            h = max(o, c) + sp * 0.5
            l = max(0.3, min(o, c) - sp * 0.5)
            v = int(base_vol * rng.uniform(0.75, 1.35))
            px = c

        bars.append({
            "trade_date": dt,
            "open_price": round(float(o), 2),
            "high_price": round(float(h), 2),
            "low_price": round(float(l), 2),
            "close_price": round(float(c), 2),
            "adj_close": round(float(c), 2),
            "volume": v,
            "days_to_earnings": days_to_earnings if i >= n - 5 else None,
        })
    return bars


def _build_5y_pit_financials(
    ticker: str,
    shares_m: float,
    rev_base_m: float,
    rev_growth: float,
    gp_margin: float,
    ebit_margin: float,
    cfo_margin: float,
    capex_margin: float,
    cash_m: float,
    debt_m: float,
    equity_m: float,
    ca_m: float,
    cl_m: float,
    ppe_m: float,
    ar_ratio: float = 0.12,
    sga_ratio: float = 0.18,
    div_yield_amt_m: float = 0.0,
    buyback_m: float = 0.0,
    sbc_m: float = 12.0,
    ffo_m: float | None = None,
    cyclical_pattern: list[float] | None = None,
    manipulate_latest: bool = False,
    distress_latest: bool = False,
    accrual_trap_latest: bool = False,
    use_null_filing_for_latest: bool = False,
) -> list[dict[str, Any]]:
    """Build 5 FY statements (2021-2025) + 1 TTM statement with realistic PIT available_date."""
    M = 1_000_000.0
    rows: list[dict[str, Any]] = []
    years = [2021, 2022, 2023, 2024, 2025]

    for idx, yr in enumerate(years):
        cyc_mult = cyclical_pattern[idx] if cyclical_pattern else 1.0
        scale = ((1.0 + rev_growth) ** idx) * cyc_mult
        rev = rev_base_m * M * scale
        # Improving F-score trends for healthy companies
        gm = gp_margin + (0.004 * idx if not manipulate_latest else -0.02 * idx)
        gp = rev * gm
        cogs = rev - gp
        sga = rev * sga_ratio
        dep = ppe_m * M * 0.11
        ebit = rev * ebit_margin * (1.0 + 0.02 * idx)
        ebitda = ebit + dep
        int_exp = debt_m * M * 0.045
        pretax = ebit - int_exp
        tax = max(0.0, pretax * 0.21)
        ni = pretax - tax
        cfo = rev * cfo_margin * (1.0 + 0.025 * idx)
        capex = rev * capex_margin
        sbc = sbc_m * M
        divs = div_yield_amt_m * M
        buybacks = buyback_m * M

        # Balance sheet progression (improving leverage & current ratio over time for healthy firms)
        sh_dil = shares_m * M * ((0.985 ** idx) if buyback_m > 0 else (1.0 + 0.003 * idx))
        ca = ca_m * M * (1.0 + 0.05 * idx)
        cl = cl_m * M * (1.0 + 0.015 * idx)
        ppe = ppe_m * M * (1.0 + 0.03 * idx)
        ta = ca + ppe + rev * 0.25
        ltd = max(0.0, debt_m * M * (0.94 ** idx))
        std = ltd * 0.12
        t_debt = ltd + std
        tl = cl + ltd + ta * 0.06
        eq = max(equity_m * M * (1.0 + 0.07 * idx), ta - tl)
        re = eq * 0.65
        ar = rev * ar_ratio
        cash = cash_m * M * (1.0 + 0.08 * idx)
        tbv = eq * 0.85

        # Inject specific forensic trap anomalies in the latest year if flagged
        if idx == len(years) - 1:
            if manipulate_latest:
                # Inflate AR (DSRI surge), compress GP margin (GMI), spike accruals (TATA), bloat SGA
                ar = rev * (ar_ratio * 2.4)
                gp = rev * (gm * 0.72)
                cogs = rev - gp
                sga = rev * (sga_ratio * 0.75)
                ni = rev * 0.24
                cfo = rev * -0.04
                ca = ta * 0.30
                ppe = ta * 0.18
            elif distress_latest:
                # Negative working capital, negative retained earnings, collapsing EBIT, heavy liabilities
                ca = ta * 0.15
                cl = ta * 0.42
                re = -ta * 0.48
                ebit = -rev * 0.08
                ebitda = ebit + dep
                ni = -rev * 0.12
                cfo = -rev * 0.05
                ltd = ta * 0.55
                t_debt = ltd * 1.15
                tl = ta * 0.92
                eq = max(10.0 * M, ta - tl)
            elif accrual_trap_latest:
                # Large positive net income but negative operating cash flow -> Sloan accruals > 0.18
                ni = ta * 0.16
                cfo = -ta * 0.06

        p_end = f"{yr}-12-31"
        f_date = None if (use_null_filing_for_latest and idx == len(years) - 1) else f"{yr + 1}-02-24"
        avail = compute_available_date(p_end, f_date)

        rows.append({
            "ticker": ticker,
            "period_type": "FY",
            "period_end_date": p_end,
            "filing_date": f_date,
            "available_date": avail,
            "revenue": round(rev, 2),
            "cost_of_revenue": round(cogs, 2),
            "gross_profit": round(gp, 2),
            "sga_expense": round(sga, 2),
            "depreciation_amort": round(dep, 2),
            "ebit": round(ebit, 2),
            "ebitda": round(ebitda, 2),
            "interest_expense": round(int_exp, 2),
            "tax_expense": round(tax, 2),
            "pretax_income": round(pretax, 2),
            "net_income": round(ni, 2),
            "cfo": round(cfo, 2),
            "capex": round(capex, 2),
            "stock_based_comp": round(sbc, 2),
            "dividends_paid": round(divs, 2),
            "share_repurchases": round(buybacks, 2),
            "ffo": round(ffo_m * M * (1.0 + 0.04 * idx), 2) if ffo_m is not None else None,
            "cash_and_equiv": round(cash, 2),
            "accounts_receivable": round(ar, 2),
            "current_assets": round(ca, 2),
            "ppe_net": round(ppe, 2),
            "total_assets": round(ta, 2),
            "current_liabilities": round(cl, 2),
            "short_term_debt": round(std, 2),
            "long_term_debt": round(ltd, 2),
            "total_debt": round(t_debt, 2),
            "total_liabilities": round(tl, 2),
            "retained_earnings": round(re, 2),
            "preferred_stock": 0.0,
            "minority_interest": 0.0,
            "shareholders_equity": round(eq, 2),
            "tangible_book_value": round(tbv, 2),
            "shares_diluted": round(sh_dil, 2),
        })

    # TTM row reflecting latest 2026 Q3 rolling figures (available 2026-11-08)
    latest_fy = dict(rows[-1])
    latest_fy["period_type"] = "TTM"
    latest_fy["period_end_date"] = "2026-09-30"
    latest_fy["filing_date"] = None if use_null_filing_for_latest else "2026-11-08"
    latest_fy["available_date"] = compute_available_date(latest_fy["period_end_date"], latest_fy["filing_date"])
    if not (manipulate_latest or distress_latest or accrual_trap_latest):
        latest_fy["revenue"] = round(latest_fy["revenue"] * 1.04, 2)
        latest_fy["gross_profit"] = round(latest_fy["gross_profit"] * 1.055, 2)
        latest_fy["ebit"] = round(latest_fy["ebit"] * 1.06, 2)
        latest_fy["ebitda"] = round(latest_fy["ebitda"] * 1.055, 2)
        latest_fy["net_income"] = round(latest_fy["net_income"] * 1.06, 2)
        latest_fy["cfo"] = round(latest_fy["cfo"] * 1.07, 2)
        latest_fy["current_assets"] = round(latest_fy["current_assets"] * 1.04, 2)
        latest_fy["current_liabilities"] = round(latest_fy["current_liabilities"] * 0.98, 2)
        latest_fy["long_term_debt"] = round(latest_fy["long_term_debt"] * 0.94, 2)
        latest_fy["total_assets"] = round(latest_fy["total_assets"] * 1.01, 2)
        if buyback_m > 0:
            latest_fy["shares_diluted"] = round(latest_fy["shares_diluted"] * 0.99, 2)
    rows.append(latest_fy)
    return rows


def seed_database(conn: sqlite3.Connection) -> dict[str, Any]:
    """
    Populate SQLite with 24 rich US equities covering all Dual-Engine archetypes,
    sector-routed benchmarks (JPM, O, NEE), cyclicals, forensic traps, delisted tickers,
    illiquid microcap, and 6 active portfolio positions.
    """
    existing = conn.execute("SELECT COUNT(*) AS cnt FROM securities").fetchone()
    if existing and existing["cnt"] > 0:
        return {"seeded": False, "reason": "Database already populated"}

    dates = _trading_dates("2026-12-09", 320)

    specs: list[dict[str, Any]] = [
        # --- 5 PRIME RESONANCE (Value + Forensic Pass + Stage 2 + RS>=70 + Tight VCP) ---
        {
            "sec": ("KLAC", "KLA Corporation (Model PIT)", "NASDAQ", "Information Technology", "Semiconductor Equipment", 0, 1, None),
            "bars": _generate_vcp_bars(dates, 36.0, 68.5, waves=(0.19, 0.10, 0.042), base_vol=1_800_000, seed=101, breakout_last_bar=True, days_to_earnings=28),
            "fin": dict(shares_m=135.0, rev_base_m=6200, rev_growth=0.09, gp_margin=0.61, ebit_margin=0.38, cfo_margin=0.36, capex_margin=0.04, cash_m=2400, debt_m=1800, equity_m=4200, ca_m=4800, cl_m=1600, ppe_m=1500, buyback_m=450, div_yield_amt_m=220, sbc_m=95),
            "beta": 0.96,
        },
        {
            "sec": ("PHM", "PulteGroup Inc. (Model PIT)", "NYSE", "Consumer Discretionary", "Homebuilding", 0, 1, None),
            "bars": _generate_vcp_bars(dates, 42.0, 84.0, waves=(0.18, 0.095, 0.048), base_vol=1_650_000, seed=102, breakout_last_bar=True, days_to_earnings=40),
            "fin": dict(shares_m=210.0, rev_base_m=11800, rev_growth=0.08, gp_margin=0.29, ebit_margin=0.19, cfo_margin=0.17, capex_margin=0.015, cash_m=1900, debt_m=1200, equity_m=9500, ca_m=11200, cl_m=2600, ppe_m=1400, buyback_m=700, div_yield_amt_m=160, sbc_m=45),
            "beta": 0.94,
        },
        {
            "sec": ("MLI", "Mueller Industries (Model PIT)", "NYSE", "Industrials", "Metal Fabrication", 0, 1, None),
            "bars": _generate_vcp_bars(dates, 21.0, 56.0, waves=(0.17, 0.09, 0.038), base_vol=1_100_000, seed=103, breakout_last_bar=False, days_to_earnings=32),
            "fin": dict(shares_m=112.0, rev_base_m=2900, rev_growth=0.07, gp_margin=0.31, ebit_margin=0.21, cfo_margin=0.19, capex_margin=0.025, cash_m=1100, debt_m=80, equity_m=2350, ca_m=2200, cl_m=420, ppe_m=620, buyback_m=140, div_yield_amt_m=95, sbc_m=18),
            "beta": 0.91,
        },
        {
            "sec": ("EXP", "Eagle Materials Inc. (Model PIT)", "NYSE", "Materials", "Construction Materials", 0, 1, None),
            "bars": _generate_vcp_bars(dates, 55.0, 118.0, waves=(0.21, 0.11, 0.049), base_vol=950_000, seed=104, breakout_last_bar=True, days_to_earnings=48),
            "fin": dict(shares_m=34.0, rev_base_m=1750, rev_growth=0.08, gp_margin=0.32, ebit_margin=0.26, cfo_margin=0.25, capex_margin=0.04, cash_m=180, debt_m=750, equity_m=1350, ca_m=780, cl_m=260, ppe_m=1650, buyback_m=190, div_yield_amt_m=34, sbc_m=15),
            "beta": 0.95,
        },
        {
            "sec": ("BLDR", "Builders FirstSource (Model PIT)", "NYSE", "Industrials", "Building Products", 0, 1, None),
            "bars": _generate_vcp_bars(dates, 48.0, 96.0, waves=(0.20, 0.105, 0.052), base_vol=1_400_000, seed=105, breakout_last_bar=False, days_to_earnings=55),
            "fin": dict(shares_m=122.0, rev_base_m=13500, rev_growth=0.06, gp_margin=0.33, ebit_margin=0.135, cfo_margin=0.13, capex_margin=0.02, cash_m=450, debt_m=2400, equity_m=5100, ca_m=4900, cl_m=1900, ppe_m=2200, buyback_m=800, div_yield_amt_m=0, sbc_m=55),
            "beta": 0.98,
        },

        # --- 5 PURE EMPIRICAL VALUE (Magic Formula, Acquirer, Trending Value, Quality Compounder, Net-Net + Falling Knife) ---
        {
            "sec": ("CPRT", "Copart Inc. (Model PIT)", "NASDAQ", "Industrials", "Auto Auctions", 0, 1, None),
            "bars": _generate_trend_bars(dates, 48.0, 63.0, vol_daily_pct=0.012, base_vol=2_400_000, seed=201),
            "fin": dict(shares_m=960.0, rev_base_m=3100, rev_growth=0.10, gp_margin=0.46, ebit_margin=0.38, cfo_margin=0.36, capex_margin=0.06, cash_m=3100, debt_m=120, equity_m=7100, ca_m=4600, cl_m=620, ppe_m=3100, buyback_m=120, div_yield_amt_m=0, sbc_m=45),
            "beta": 0.88,
        },
        {
            "sec": ("ACQR", "Acquirer Steel Corp (Model PIT)", "NYSE", "Materials", "Industrial Manufacturing", 0, 1, None),
            "bars": _generate_trend_bars(dates, 22.0, 25.5, vol_daily_pct=0.014, base_vol=1_150_000, seed=202),
            "fin": dict(shares_m=80.0, rev_base_m=2400, rev_growth=0.04, gp_margin=0.25, ebit_margin=0.16, cfo_margin=0.15, capex_margin=0.03, cash_m=580, debt_m=220, equity_m=1950, ca_m=1450, cl_m=390, ppe_m=920, buyback_m=110, div_yield_amt_m=60, sbc_m=10),
            "beta": 0.92,
        },
        {
            "sec": ("URI", "United Rentals (Model PIT)", "NYSE", "Industrials", "Equipment Rental", 0, 1, None),
            "bars": _generate_trend_bars(dates, 310.0, 395.0, vol_daily_pct=0.015, base_vol=900_000, seed=203),
            "fin": dict(shares_m=66.0, rev_base_m=11500, rev_growth=0.09, gp_margin=0.41, ebit_margin=0.26, cfo_margin=0.29, capex_margin=0.11, cash_m=450, debt_m=7200, equity_m=8200, ca_m=3600, cl_m=2100, ppe_m=13200, buyback_m=950, div_yield_amt_m=420, sbc_m=75),
            "beta": 1.12,
        },
        {
            "sec": ("NETN", "NetNet Cash Holdings (Model PIT)", "NASDAQ", "Information Technology", "Legacy Hardware", 0, 1, None),
            "bars": _generate_trend_bars(dates, 13.5, 11.8, vol_daily_pct=0.013, base_vol=850_000, seed=204),
            "fin": dict(shares_m=40.0, rev_base_m=480, rev_growth=0.01, gp_margin=0.34, ebit_margin=0.08, cfo_margin=0.09, capex_margin=0.01, cash_m=680, debt_m=20, equity_m=860, ca_m=890, cl_m=110, ppe_m=90, buyback_m=25, div_yield_amt_m=12, sbc_m=4),
            "beta": 0.78,
        },
        {
            "sec": ("KNFE", "KnifeTurn Value Retail (Model PIT)", "NYSE", "Consumer Discretionary", "Specialty Retail", 0, 1, None),
            "bars": _generate_trend_bars(dates, 46.0, 26.0, vol_daily_pct=0.018, base_vol=1_350_000, seed=205),
            "fin": dict(shares_m=70.0, rev_base_m=3200, rev_growth=0.03, gp_margin=0.36, ebit_margin=0.11, cfo_margin=0.11, capex_margin=0.025, cash_m=480, debt_m=240, equity_m=1850, ca_m=1420, cl_m=480, ppe_m=780, buyback_m=40, div_yield_amt_m=35, sbc_m=12),
            "beta": 0.95,
        },

        # --- 3 PURE MM MOMENTUM VCP (Stage 2 + Tight VCP, Extended Valuation > 1.3x IV) ---
        {
            "sec": ("DECK", "Deckers Outdoor (Model PIT)", "NYSE", "Consumer Discretionary", "Footwear & Apparel", 0, 1, None),
            "bars": _generate_vcp_bars(dates, 72.0, 165.0, waves=(0.18, 0.085, 0.039), base_vol=1_900_000, seed=301, breakout_last_bar=False, days_to_earnings=2),
            "fin": dict(shares_m=150.0, rev_base_m=3100, rev_growth=0.11, gp_margin=0.54, ebit_margin=0.20, cfo_margin=0.18, capex_margin=0.025, cash_m=1250, debt_m=50, equity_m=2250, ca_m=2100, cl_m=580, ppe_m=420, buyback_m=240, div_yield_amt_m=0, sbc_m=38),
            "beta": 1.15,
        },
        {
            "sec": ("FICO", "Fair Isaac Corp (Model PIT)", "NYSE", "Information Technology", "Analytics Software", 0, 1, None),
            "bars": _generate_vcp_bars(dates, 420.0, 920.0, waves=(0.16, 0.08, 0.035), base_vol=420_000, seed=302, breakout_last_bar=True, days_to_earnings=38),
            "fin": dict(shares_m=24.5, rev_base_m=1320, rev_growth=0.09, gp_margin=0.79, ebit_margin=0.41, cfo_margin=0.39, capex_margin=0.015, cash_m=220, debt_m=1650, equity_m=850, ca_m=690, cl_m=340, ppe_m=180, buyback_m=420, div_yield_amt_m=0, sbc_m=115),
            "beta": 1.18,
        },
        {
            "sec": ("HUBB", "Hubbell Inc. (Model PIT)", "NYSE", "Industrials", "Electrical Equipment", 0, 1, None),
            "bars": _generate_vcp_bars(dates, 150.0, 298.0, waves=(0.19, 0.092, 0.044), base_vol=680_000, seed=303, breakout_last_bar=False, days_to_earnings=41),
            "fin": dict(shares_m=53.6, rev_base_m=4400, rev_growth=0.06, gp_margin=0.33, ebit_margin=0.17, cfo_margin=0.16, capex_margin=0.025, cash_m=420, debt_m=1200, equity_m=2950, ca_m=2200, cl_m=850, ppe_m=920, buyback_m=110, div_yield_amt_m=240, sbc_m=28),
            "beta": 1.05,
        },

        # --- 3 SECTOR-ROUTED BENCHMARKS (Financials, Real Estate, Utilities) ---
        {
            "sec": ("JPM", "JPMorgan Chase & Co. (Model PIT)", "NYSE", "Financials", "Diversified Banks", 0, 1, None),
            "bars": _generate_trend_bars(dates, 145.0, 212.0, vol_daily_pct=0.012, base_vol=8_500_000, seed=401),
            "fin": dict(shares_m=2850.0, rev_base_m=128000, rev_growth=0.06, gp_margin=0.72, ebit_margin=0.40, cfo_margin=0.38, capex_margin=0.02, cash_m=420000, debt_m=380000, equity_m=315000, ca_m=620000, cl_m=480000, ppe_m=32000, buyback_m=14000, div_yield_amt_m=13200, sbc_m=2800),
            "beta": 1.02,
        },
        {
            "sec": ("O", "Realty Income Corp (Model PIT)", "NYSE", "Real Estate", "Retail REITs", 0, 1, None),
            "bars": _generate_trend_bars(dates, 51.0, 56.5, vol_daily_pct=0.011, base_vol=4_800_000, seed=402),
            "fin": dict(shares_m=860.0, rev_base_m=3400, rev_growth=0.08, gp_margin=0.88, ebit_margin=0.44, cfo_margin=0.68, capex_margin=0.02, cash_m=380, debt_m=21500, equity_m=33500, ca_m=1200, cl_m=950, ppe_m=52000, buyback_m=0, div_yield_amt_m=2450, sbc_m=25, ffo_m=3150),
            "beta": 0.78,
        },
        {
            "sec": ("NEE", "NextEra Energy (Model PIT)", "NYSE", "Utilities", "Electric Utilities", 0, 1, None),
            "bars": _generate_trend_bars(dates, 62.0, 72.0, vol_daily_pct=0.012, base_vol=7_100_000, seed=403),
            "fin": dict(shares_m=2050.0, rev_base_m=21500, rev_growth=0.05, gp_margin=0.58, ebit_margin=0.31, cfo_margin=0.42, capex_margin=0.22, cash_m=2400, debt_m=64000, equity_m=49000, ca_m=11500, cl_m=16500, ppe_m=118000, buyback_m=0, div_yield_amt_m=3900, sbc_m=160),
            "beta": 0.68,
        },

        # --- 2 CYCLICALS (Normalized 5Y EBIT vs TTM peak/trough) ---
        {
            "sec": ("NUE", "Nucor Corporation (Model PIT)", "NYSE", "Materials", "Steel Producers", 1, 1, None),
            "bars": _generate_trend_bars(dates, 138.0, 146.0, vol_daily_pct=0.017, base_vol=1_550_000, seed=501),
            "fin": dict(shares_m=242.0, rev_base_m=28500, rev_growth=0.03, gp_margin=0.24, ebit_margin=0.18, cfo_margin=0.17, capex_margin=0.06, cash_m=4900, debt_m=6200, equity_m=19800, ca_m=14200, cl_m=3900, ppe_m=12100, buyback_m=1400, div_yield_amt_m=520, sbc_m=65, cyclical_pattern=[0.82, 1.25, 1.12, 0.88, 1.38]),
            "beta": 1.25,
        },
        {
            "sec": ("VLO", "Valero Energy (Model PIT)", "NYSE", "Energy", "Oil & Gas Refining", 1, 1, None),
            "bars": _generate_trend_bars(dates, 118.0, 129.0, vol_daily_pct=0.018, base_vol=2_200_000, seed=502),
            "fin": dict(shares_m=325.0, rev_base_m=115000, rev_growth=0.02, gp_margin=0.10, ebit_margin=0.065, cfo_margin=0.07, capex_margin=0.018, cash_m=5100, debt_m=9200, equity_m=25400, ca_m=23500, cl_m=14100, ppe_m=29800, buyback_m=2400, div_yield_amt_m=1350, sbc_m=80, cyclical_pattern=[0.75, 1.35, 1.22, 0.90, 1.28]),
            "beta": 1.22,
        },

        # --- 3 FORENSIC TRAP REJECTS (M-Score, Altman Z, Sloan Accruals) ---
        {
            "sec": ("TRAP_M", "Apex Inflated Tech (Forensic Trap)", "NASDAQ", "Information Technology", "Enterprise Software", 0, 1, None),
            "bars": _generate_trend_bars(dates, 54.0, 38.0, vol_daily_pct=0.021, base_vol=1_500_000, seed=601),
            "fin": dict(shares_m=90.0, rev_base_m=1200, rev_growth=0.08, gp_margin=0.68, ebit_margin=0.14, cfo_margin=0.12, capex_margin=0.03, cash_m=300, debt_m=850, equity_m=1400, ca_m=1100, cl_m=520, ppe_m=480, manipulate_latest=True, use_null_filing_for_latest=True),
            "beta": 1.42,
        },
        {
            "sec": ("ZOMB_Z", "Leveraged Retail Holdings (Distress Trap)", "NYSE", "Consumer Discretionary", "Department Stores", 0, 1, None),
            "bars": _generate_trend_bars(dates, 18.0, 11.5, vol_daily_pct=0.024, base_vol=2_100_000, seed=602),
            "fin": dict(shares_m=110.0, rev_base_m=3400, rev_growth=-0.03, gp_margin=0.22, ebit_margin=0.04, cfo_margin=0.03, capex_margin=0.02, cash_m=120, debt_m=2200, equity_m=480, ca_m=950, cl_m=900, ppe_m=1400, distress_latest=True),
            "beta": 1.65,
        },
        {
            "sec": ("ACCR_S", "PaperProfit Industrial (Accrual Trap)", "NYSE", "Industrials", "Machinery", 0, 1, None),
            "bars": _generate_trend_bars(dates, 41.0, 34.0, vol_daily_pct=0.017, base_vol=980_000, seed=603),
            "fin": dict(shares_m=65.0, rev_base_m=1600, rev_growth=0.05, gp_margin=0.32, ebit_margin=0.13, cfo_margin=0.08, capex_margin=0.03, cash_m=190, debt_m=680, equity_m=1320, ca_m=880, cl_m=410, ppe_m=720, accrual_trap_latest=True),
            "beta": 1.28,
        },

        # --- 2 DELISTED HISTORICAL STOCKS (Included in Backtest up to delisted_date) ---
        {
            "sec": ("DLST1", "Legacy BioSystems (Delisted)", "NASDAQ", "Health Care", "Biotech Equipment", 0, 0, dates[-40]),
            "bars": _generate_trend_bars(dates[:-39], 28.0, 14.0, vol_daily_pct=0.022, base_vol=1_100_000, seed=701, gap_down_last_days=4),
            "fin": dict(shares_m=55.0, rev_base_m=620, rev_growth=-0.04, gp_margin=0.38, ebit_margin=0.05, cfo_margin=0.02, capex_margin=0.03, cash_m=95, debt_m=640, equity_m=320, ca_m=390, cl_m=410, ppe_m=420, distress_latest=True),
            "beta": 1.58,
        },
        {
            "sec": ("DLST2", "Midwest Freight Corp (Delisted)", "NYSE", "Industrials", "Trucking", 0, 0, dates[-22]),
            "bars": _generate_trend_bars(dates[:-21], 36.0, 22.0, vol_daily_pct=0.019, base_vol=920_000, seed=702, gap_down_last_days=3),
            "fin": dict(shares_m=48.0, rev_base_m=1450, rev_growth=-0.02, gp_margin=0.20, ebit_margin=0.04, cfo_margin=0.03, capex_margin=0.05, cash_m=80, debt_m=920, equity_m=410, ca_m=420, cl_m=490, ppe_m=1050, distress_latest=True),
            "beta": 1.48,
        },

        # --- 1 ILLIQUID MICROCAP (< $200M Market Cap -> EXCLUDED_LIQUIDITY) ---
        {
            "sec": ("MICR_X", "MicroCap NanoTools (Illiquid)", "NASDAQ", "Information Technology", "Electronic Components", 0, 1, None),
            "bars": _generate_trend_bars(dates, 5.2, 6.4, vol_daily_pct=0.025, base_vol=45_000, seed=801),
            "fin": dict(shares_m=18.0, rev_base_m=95, rev_growth=0.06, gp_margin=0.40, ebit_margin=0.14, cfo_margin=0.13, capex_margin=0.02, cash_m=28, debt_m=5, equity_m=85, ca_m=62, cl_m=16, ppe_m=28),
            "beta": 1.35,
        },
    ]

    latest_prices: dict[str, float] = {}
    for item in specs:
        t, name, exch, sector, ind, is_cyc, is_act, delist_dt = item["sec"]
        conn.execute(
            """
            INSERT OR REPLACE INTO securities
            (ticker, company_name, exchange, currency, gics_sector, gics_industry, is_cyclical, is_active, delisted_date)
            VALUES (?, ?, ?, 'USD', ?, ?, ?, ?, ?)
            """,
            (t, name, exch, sector, ind, is_cyc, is_act, delist_dt),
        )

        fin_rows = _build_5y_pit_financials(ticker=t, **item["fin"])
        shares_now = float(fin_rows[-1]["shares_diluted"])
        for fr in fin_rows:
            cols = list(fr.keys())
            placeholders = ",".join("?" for _ in cols)
            conn.execute(
                f"INSERT OR REPLACE INTO financial_statements_pit ({','.join(cols)}) VALUES ({placeholders})",
                [fr[c] for c in cols],
            )

        bars = item["bars"]
        latest_prices[t] = float(bars[-1]["close_price"])
        closes = [b["close_price"] for b in bars]
        vols = [b["volume"] for b in bars]

        for idx, b in enumerate(bars):
            c = b["close_price"]
            mcap = round(c * shares_now, 2)
            start_v = max(0, idx - 29)
            avg_dv = float(np.mean([closes[k] * vols[k] for k in range(start_v, idx + 1)]))
            sma200 = float(np.mean(closes[max(0, idx - 199) : idx + 1]))
            mom6 = (c / closes[idx - 126] - 1.0) if idx >= 126 else (c / closes[0] - 1.0)
            conn.execute(
                """
                INSERT OR REPLACE INTO daily_market_data
                (ticker, trade_date, open_price, high_price, low_price, close_price, adj_close,
                 volume, market_cap, avg_daily_vol_30d_usd, sma_200, momentum_6m, momentum_6m_pct_rank, beta_2y, days_to_earnings)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 50.0, ?, ?)
                """,
                (
                    t,
                    b["trade_date"],
                    b["open_price"],
                    b["high_price"],
                    b["low_price"],
                    c,
                    b["adj_close"],
                    b["volume"],
                    mcap,
                    round(avg_dv, 2),
                    round(sma200, 2),
                    round(mom6, 4),
                    item["beta"],
                    b["days_to_earnings"],
                ),
            )

    # Seed 6 realistic portfolio positions demonstrating all Value + MM Exit scenarios
    klac_px = latest_prices["KLAC"]
    klac_entry = round(klac_px / 1.16, 2)
    klac_init_stop = round(klac_entry * 0.938, 2)

    deck_px = latest_prices["DECK"]
    deck_entry = round(deck_px * 0.96, 2)  # < 12% cushion with 2 days to earnings -> Stage 7 Earnings Guard
    deck_init_stop = round(deck_entry * 0.94, 2)

    trap_px = latest_prices["TRAP_M"]
    cprt_px = latest_prices["CPRT"]
    uri_px = latest_prices["URI"]
    jpm_px = latest_prices["JPM"]

    positions_seed = [
        # 1. KLAC (RESONANCE): +16% gain (>= 2.5R) -> MOVE_STOP_TO_BREAKEVEN + SELL_INTO_STRENGTH_PARTIAL
        ("KLAC", "RESONANCE", "RESONANCE", dates[-19], 220, 220, klac_entry, klac_init_stop, klac_init_stop, 0, 0, 12.0),
        # 2. DECK (MM_VCP): 2d to earnings with +4% cushion (< 12%) -> EARNINGS_RISK_REDUCE
        ("DECK", "MM_VCP", "MM_VCP", dates[-9], 80, 80, deck_entry, deck_init_stop, deck_init_stop, 0, 0, 10.0),
        # 3. TRAP_M (VALUE): Beneish M > -1.78 + oversized -> EXIT-01 CRITICAL overrides EXIT-05
        ("TRAP_M", "VALUE", "COMPOSITE", dates[-45], 650, 650, round(trap_px * 1.15, 2), None, None, 0, 0, 10.0),
        # 4. CPRT (VALUE): Price > 1.25x IV_Base -> EXIT-02 TRIM_50_PERCENT
        ("CPRT", "VALUE", "QUALITY_COMPOUNDER", dates[-120], 180, 180, round(cprt_px * 0.78, 2), None, None, 0, 0, 10.0),
        # 5. URI (VALUE): Concentration > 15% cap -> EXIT-05 RISK_CAP
        ("URI", "VALUE", "COMPOSITE", dates[-95], 62, 62, round(uri_px * 0.85, 2), None, None, 0, 0, 10.0),
        # 6. JPM (VALUE): Sector-routed healthy bank position
        ("JPM", "VALUE", "COMPOSITE", dates[-60], 45, 45, round(jpm_px * 0.92, 2), None, None, 0, 0, 8.0),
    ]
    for p in positions_seed:
        conn.execute(
            """
            INSERT INTO portfolio_positions
            (ticker, engine_type, strategy_tag, entry_date, shares_initial, shares_held,
             avg_cost_basis, initial_stop_loss, current_stop_loss, free_roll_active, partial_sold_2r, target_weight_pct, is_open)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1)
            """,
            p,
        )

    return {"seeded": True, "tickers_count": len(specs), "dates_count": len(dates), "latest_date": dates[-1]}
