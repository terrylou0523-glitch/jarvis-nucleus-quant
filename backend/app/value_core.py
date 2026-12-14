from __future__ import annotations

import json
import math
import statistics
from typing import Any

SECTOR_ROUTED_TYPES = {"Financials", "Real Estate", "Utilities"}

VALUE_PRESETS = (
    "COMPOSITE_ALPHA",
    "MAGIC_FORMULA",
    "ACQUIRERS_MULTIPLE",
    "TRENDING_VALUE",
    "QUALITY_COMPOUNDER",
    "DEEP_VALUE_NETNET",
)


def _finite_value(value: Any, default: float | None = None) -> float | None:
    """Pandas turns nullable SQLite numbers into NaN in mixed daily series."""
    if value is None or isinstance(value, bool):
        return default
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return default
    return number if math.isfinite(number) else default


def _frozen_scores(values, reference, key, higher_is_better):
    """Never rank a missing factor or include it in a frozen comparison population."""
    from bisect import bisect_left

    current = [_finite_value(x) for x in values]
    if key not in reference:
        reference[key] = sorted(x for x in current if x is not None)
    else:
        reference[key] = sorted(x for v in reference[key] if (x := _finite_value(v)) is not None)
    population = reference[key]
    scores = []
    for x in current:
        if x is None:
            scores.append(0.0)
        elif len(population) < 2:
            scores.append(50.0)
        else:
            pct = min(1.0, bisect_left(population, x) / (len(population) - 1))
            scores.append(round((pct if higher_is_better else 1 - pct) * 100, 2))
    return scores


def _safe_div(num: float | None, den: float | None, default: float | None = None) -> float | None:
    if num is None or den is None or den == 0:
        return default
    return float(num) / float(den)


def _clamp(val: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, val))


def _nz(val: float | None, default: float = 0.0) -> float:
    return default if val is None else float(val)


def calc_beneish_m_score(curr: dict[str, Any], prev: dict[str, Any] | None) -> dict[str, Any]:
    """Calculate 8-factor Beneish M-Score. Veto > -1.78; warning [-2.22, -1.78]; safe < -2.22."""
    if not prev:
        return {"m_score": None, "status": "INSUFFICIENT_HISTORY", "components": {}}

    rev_t = _nz(curr.get("revenue"))
    rev_p = _nz(prev.get("revenue"))
    ar_t = _nz(curr.get("accounts_receivable"))
    ar_p = _nz(prev.get("accounts_receivable"))
    gp_t = _nz(curr.get("gross_profit"))
    gp_p = _nz(prev.get("gross_profit"))
    ca_t = _nz(curr.get("current_assets"))
    ca_p = _nz(prev.get("current_assets"))
    ppe_t = _nz(curr.get("ppe_net"))
    ppe_p = _nz(prev.get("ppe_net"))
    ta_t = _nz(curr.get("total_assets"))
    ta_p = _nz(prev.get("total_assets"))
    dep_t = _nz(curr.get("depreciation_amort"))
    dep_p = _nz(prev.get("depreciation_amort"))
    sga_t = _nz(curr.get("sga_expense"))
    sga_p = _nz(prev.get("sga_expense"))
    cl_t = _nz(curr.get("current_liabilities"))
    cl_p = _nz(prev.get("current_liabilities"))
    ltd_t = _nz(curr.get("long_term_debt"))
    ltd_p = _nz(prev.get("long_term_debt"))
    ni_t = _nz(curr.get("net_income"))
    cfo_t = _nz(curr.get("cfo"))

    dsri = _safe_div(_safe_div(ar_t, rev_t), _safe_div(ar_p, rev_p), 1.0) or 1.0
    gmi = _safe_div(_safe_div(gp_p, rev_p), _safe_div(gp_t, rev_t), 1.0) or 1.0

    non_hard_t = 1.0 - _safe_div(ca_t + ppe_t, ta_t, 1.0)
    non_hard_p = 1.0 - _safe_div(ca_p + ppe_p, ta_p, 1.0)
    aqi = _safe_div(non_hard_t, non_hard_p, 1.0)
    if aqi is None or not math.isfinite(aqi):
        aqi = 1.0

    sgi = _safe_div(rev_t, rev_p, 1.0) or 1.0

    dep_rate_p = _safe_div(dep_p, dep_p + ppe_p)
    dep_rate_t = _safe_div(dep_t, dep_t + ppe_t)
    depi = _safe_div(dep_rate_p, dep_rate_t, 1.0) or 1.0

    sgai = _safe_div(_safe_div(sga_t, rev_t), _safe_div(sga_p, rev_p), 1.0) or 1.0

    lev_t = _safe_div(cl_t + ltd_t, ta_t)
    lev_p = _safe_div(cl_p + ltd_p, ta_p)
    lvgi = _safe_div(lev_t, lev_p, 1.0) or 1.0

    tata = _safe_div(ni_t - cfo_t, ta_t, 0.0) or 0.0

    m_score = (
        -4.84
        + 0.92 * dsri
        + 0.528 * gmi
        + 0.404 * aqi
        + 0.892 * sgi
        + 0.115 * depi
        - 0.172 * sgai
        + 4.679 * tata
        - 0.327 * lvgi
    )
    if m_score > -1.78:
        status = "VETO"
    elif m_score >= -2.22:
        status = "WARNING"
    else:
        status = "SAFE"

    return {
        "m_score": round(m_score, 4),
        "status": status,
        "components": {
            "DSRI": round(dsri, 4),
            "GMI": round(gmi, 4),
            "AQI": round(aqi, 4),
            "SGI": round(sgi, 4),
            "DEPI": round(depi, 4),
            "SGAI": round(sgai, 4),
            "LVGI": round(lvgi, 4),
            "TATA": round(tata, 4),
        },
    }


def calc_altman_z_score(curr: dict[str, Any], market_cap: float) -> dict[str, Any]:
    """Calculate Altman Z-Score for non-financial corporates. Veto < 1.81; grey [1.81, 2.99]; safe > 2.99."""
    ta = _nz(curr.get("total_assets"))
    if ta <= 0:
        return {"z_score": None, "status": "INSUFFICIENT_DATA"}
    wc = _nz(curr.get("current_assets")) - _nz(curr.get("current_liabilities"))
    re = _nz(curr.get("retained_earnings"))
    ebit = _nz(curr.get("ebit"))
    tl = max(_nz(curr.get("total_liabilities")), 1.0)
    rev = _nz(curr.get("revenue"))

    z = (
        1.2 * (wc / ta)
        + 1.4 * (re / ta)
        + 3.3 * (ebit / ta)
        + 0.6 * (market_cap / tl)
        + 1.0 * (rev / ta)
    )
    if z < 1.81:
        status = "VETO"
    elif z <= 2.99:
        status = "GREY_ZONE"
    else:
        status = "SAFE"
    return {"z_score": round(z, 4), "status": status}


def calc_sloan_accruals(curr: dict[str, Any], prev: dict[str, Any] | None) -> dict[str, Any]:
    """Calculate Sloan Accruals Ratio. Veto > 0.12; warning > 0.10; healthy <= 0.05."""
    ta_t = _nz(curr.get("total_assets"))
    ta_p = _nz(prev.get("total_assets"), ta_t) if prev else ta_t
    avg_ta = (ta_t + ta_p) / 2.0
    if avg_ta <= 0:
        return {"accruals": None, "status": "INSUFFICIENT_DATA"}
    accruals = (_nz(curr.get("net_income")) - _nz(curr.get("cfo"))) / avg_ta
    if accruals > 0.12:
        status = "VETO"
    elif accruals > 0.10:
        status = "WARNING"
    elif accruals <= 0.05:
        status = "EXCELLENT"
    else:
        status = "ACCEPTABLE"
    return {"accruals": round(accruals, 4), "status": status}


def calc_piotroski_f_score(history_newest_first: list[dict[str, Any]]) -> tuple[int, dict[str, Any]]:
    """
    Calculate all 9 binary Piotroski F-Score items from PIT statements ordered newest -> oldest.
    """
    if not history_newest_first:
        return 0, {}
    t = history_newest_first[0]
    p1 = history_newest_first[1] if len(history_newest_first) > 1 else None
    p2 = history_newest_first[2] if len(history_newest_first) > 2 else None

    ta_t = _nz(t.get("total_assets"), 1.0)
    ta_p1 = _nz(p1.get("total_assets"), ta_t) if p1 else ta_t
    ta_p2 = _nz(p2.get("total_assets"), ta_p1) if p2 else ta_p1

    ni_t = _nz(t.get("net_income"))
    cfo_t = _nz(t.get("cfo"))
    roa_t = ni_t / max(ta_p1, 1.0)

    f1 = roa_t > 0
    f2 = cfo_t > 0
    f4 = cfo_t > ni_t

    if p1 is not None:
        ni_p1 = _nz(p1.get("net_income"))
        roa_p1 = ni_p1 / max(ta_p2, 1.0)
        f3 = roa_t > roa_p1

        avg_ta_t = (ta_t + ta_p1) / 2.0
        avg_ta_p1 = (ta_p1 + ta_p2) / 2.0
        ltd_t = _nz(t.get("long_term_debt"))
        ltd_p1 = _nz(p1.get("long_term_debt"))
        ltd_ratio_t = ltd_t / max(avg_ta_t, 1.0)
        ltd_ratio_p1 = ltd_p1 / max(avg_ta_p1, 1.0)
        f5 = (ltd_ratio_t < ltd_ratio_p1) or (ltd_t == 0 and ltd_p1 == 0)

        cr_t = _safe_div(_nz(t.get("current_assets")), max(_nz(t.get("current_liabilities")), 1.0), 0.0) or 0.0
        cr_p1 = _safe_div(_nz(p1.get("current_assets")), max(_nz(p1.get("current_liabilities")), 1.0), 0.0) or 0.0
        f6 = cr_t > cr_p1

        sh_t = _nz(t.get("shares_diluted"))
        sh_p1 = _nz(p1.get("shares_diluted"))
        f7 = sh_t <= sh_p1

        gm_t = _safe_div(_nz(t.get("gross_profit")), max(_nz(t.get("revenue")), 1.0), 0.0) or 0.0
        gm_p1 = _safe_div(_nz(p1.get("gross_profit")), max(_nz(p1.get("revenue")), 1.0), 0.0) or 0.0
        f8 = gm_t > gm_p1

        ato_t = _nz(t.get("revenue")) / max(ta_p1, 1.0)
        ato_p1 = _nz(p1.get("revenue")) / max(ta_p2, 1.0)
        f9 = ato_t > ato_p1
    else:
        roa_p1 = None
        f3 = f5 = f6 = f7 = f8 = f9 = False

    details = {
        "F1": {"pass": bool(f1), "label": "ROA > 0", "value": round(roa_t, 4)},
        "F2": {"pass": bool(f2), "label": "CFO > 0", "value": round(cfo_t, 2)},
        "F3": {"pass": bool(f3), "label": "ROA Improving YoY", "value": round(roa_t - roa_p1, 4) if roa_p1 is not None else None},
        "F4": {"pass": bool(f4), "label": "CFO > Net Income (Cash Quality)", "value": round(cfo_t - ni_t, 2)},
        "F5": {"pass": bool(f5), "label": "Lower Long-Term Leverage or Zero Debt", "value": round(_nz(t.get("long_term_debt")), 2)},
        "F6": {"pass": bool(f6), "label": "Current Ratio Improving", "value": round(_safe_div(_nz(t.get("current_assets")), max(_nz(t.get("current_liabilities")), 1.0), 0.0) or 0.0, 3)},
        "F7": {"pass": bool(f7), "label": "No Share Dilution YoY", "value": round(_nz(t.get("shares_diluted")), 2)},
        "F8": {"pass": bool(f8), "label": "Gross Margin Expanding", "value": round((_safe_div(_nz(t.get("gross_profit")), max(_nz(t.get("revenue")), 1.0), 0.0) or 0.0), 4)},
        "F9": {"pass": bool(f9), "label": "Asset Turnover Improving", "value": round(_nz(t.get("revenue")) / max(ta_p1, 1.0), 4)},
    }
    score = sum(1 for item in details.values() if item["pass"])
    return score, details


def two_stage_dcf_per_share(
    fcf_per_share: float,
    g1: float,
    hurdle_rate: float = 0.10,
    terminal_g: float = 0.025,
) -> float:
    """Two-stage 10-year DCF per share: Years 1-5 at g1, Years 6-10 linearly decaying toward terminal_g."""
    if hurdle_rate <= terminal_g:
        hurdle_rate = terminal_g + 0.01
    cf = fcf_per_share
    pv_sum = 0.0
    for yr in range(1, 6):
        cf *= 1.0 + g1
        pv_sum += cf / ((1.0 + hurdle_rate) ** yr)

    target_y10_g = terminal_g
    for idx, yr in enumerate(range(6, 11), start=1):
        g_yr = g1 + (target_y10_g - g1) * (idx / 5.0)
        cf *= 1.0 + g_yr
        pv_sum += cf / ((1.0 + hurdle_rate) ** yr)

    terminal_val = cf * (1.0 + terminal_g) / (hurdle_rate - terminal_g)
    pv_tv = terminal_val / ((1.0 + hurdle_rate) ** 10)
    return pv_sum + pv_tv


def solve_reverse_dcf(
    current_price: float,
    fcf_per_share: float,
    net_cash_per_share: float,
    hurdle_rate: float = 0.10,
    terminal_g: float = 0.025,
) -> float | None:
    """Binary search solver for market-implied 5Y annual FCF growth rate. Returns None safely on non-positive FCF/price."""
    if fcf_per_share <= 0 or current_price <= 0:
        return None
    low, high = -0.30, 0.60
    if not (two_stage_dcf_per_share(fcf_per_share, low, hurdle_rate, terminal_g) + net_cash_per_share <= current_price
            <= two_stage_dcf_per_share(fcf_per_share, high, hurdle_rate, terminal_g) + net_cash_per_share):
        return None
    for _ in range(60):
        mid = (low + high) / 2.0
        est_price = two_stage_dcf_per_share(fcf_per_share, mid, hurdle_rate, terminal_g) + net_cash_per_share
        if est_price < current_price:
            low = mid
        else:
            high = mid
    return round((low + high) / 2.0, 4)


def dcf_cash_flow(stmt: dict, annual: list[dict], cyclical: bool, shares: float) -> float:
    """Enterprise cash flow proxy: add back after-tax interest before the net-debt bridge."""
    periods = annual[:3] if cyclical and annual else [stmt]
    flows = []
    for row in periods:
        tax_rate = _safe_div(row.get("tax_expense"), row.get("pretax_income"), 0.21)
        interest = abs(_nz(row.get("interest_expense")))
        flows.append(_nz(row.get("cfo")) - _nz(row.get("capex")) - _nz(row.get("stock_based_comp"))
                     + interest * (1 - _clamp(tax_rate, 0.0, 0.35)))
    return statistics.mean(flows) / shares


def compute_fcf_cagr(history_newest_first: list[dict[str, Any]]) -> float:
    """Compute Owner-Earnings CAGR across available FY history (clamped gracefully)."""
    oes = []
    for row in reversed(history_newest_first):
        oe = _nz(row.get("cfo")) - _nz(row.get("capex")) - _nz(row.get("stock_based_comp"))
        oes.append(oe)
    if len(oes) >= 2 and oes[0] > 0 and oes[-1] > 0:
        years = len(oes) - 1
        return (oes[-1] / oes[0]) ** (1.0 / years) - 1.0
    if len(history_newest_first) >= 2:
        rev_new = _nz(history_newest_first[0].get("revenue"))
        rev_old = _nz(history_newest_first[-1].get("revenue"))
        if rev_new > 0 and rev_old > 0:
            years = len(history_newest_first) - 1
            return (rev_new / rev_old) ** (1.0 / years) - 1.0
    return 0.05


def compute_roic_series(history_newest_first: list[dict[str, Any]]) -> list[float]:
    roics = []
    for row in history_newest_first:
        ebit = _nz(row.get("ebit"))
        pretax = _nz(row.get("pretax_income"))
        tax = _nz(row.get("tax_expense"))
        eff_tax = _clamp(_safe_div(tax, pretax, 0.21) or 0.21, 0.05, 0.35)
        nopat = ebit * (1.0 - eff_tax)
        cash = _nz(row.get("cash_and_equiv"))
        rev = _nz(row.get("revenue"))
        excess_cash = max(0.0, cash - 0.02 * rev)
        invested_capital = _nz(row.get("total_debt")) + _nz(row.get("shareholders_equity")) - excess_cash
        if invested_capital > 0:
            roics.append(nopat / invested_capital)
    return roics


def _percentile_ranks(values: list[float | None], higher_is_better: bool = True, default_score: float = 50.0) -> list[float]:
    valid_indices = [i for i, v in enumerate(values) if v is not None and math.isfinite(v)]
    out = [default_score] * len(values)
    if not valid_indices:
        return out
    if len(valid_indices) == 1:
        out[valid_indices[0]] = 50.0
        return out
    sorted_pairs = sorted(((values[i], i) for i in valid_indices), key=lambda x: x[0], reverse=not higher_is_better)
    n = len(sorted_pairs)
    for rank_idx, (_, orig_i) in enumerate(sorted_pairs):
        out[orig_i] = round((rank_idx / (n - 1)) * 100.0, 2)
    return out


def score_universe_value(
    stock_inputs: list[dict[str, Any]],
    min_market_cap: float = 200_000_000.0,
    min_avg_vol_usd: float = 1_000_000.0,
    rank_reference: dict | None = None,
) -> list[dict[str, Any]]:
    """
    Evaluate all 5 stages of the Empirical Quantitative Value pipeline across the universe.
    Each entry in `stock_inputs` contains:
      security, market_bar, pit_ttm, pit_fy_history (newest->oldest), peer_median_ev_ebit, peer_median_p_ffo
    """
    prelim: list[dict[str, Any]] = []

    for item in stock_inputs:
        sec = item["security"]
        bar = item["market_bar"]
        ttm = item.get("pit_ttm")
        fy_hist: list[dict[str, Any]] = item.get("pit_fy_history", [])
        current_stmt = ttm or (fy_hist[0] if fy_hist else None)
        prev_stmt = fy_hist[1] if len(fy_hist) > 1 else None
        if current_stmt and fy_hist and current_stmt.get("period_end_date") == fy_hist[0].get("period_end_date"):
            prev_stmt = fy_hist[1] if len(fy_hist) > 1 else None
        elif fy_hist:
            prev_stmt = fy_hist[0]

        ticker = sec["ticker"]
        sector = sec["gics_sector"]
        is_cyclical = bool(sec.get("is_cyclical", 0))
        price = _finite_value(bar.get("close_price"))
        market_cap = _finite_value(bar.get("market_cap"))
        avg_vol_usd = _finite_value(bar.get("avg_daily_vol_30d_usd"))
        beta = _finite_value(bar.get("beta_2y"), 1.0)
        sma_200 = _finite_value(bar.get("sma_200"), price)
        mom6m = _finite_value(bar.get("momentum_6m"), 0.0)
        mom6m_rank = _finite_value(bar.get("momentum_6m_pct_rank"), 50.0)

        flags: list[str] = []
        if price is None or price <= 0:
            flags.append("MISSING_CLOSE")
        if market_cap is None or market_cap <= 0:
            flags.append("MISSING_MARKET_CAP")
        if avg_vol_usd is None or avg_vol_usd < 0:
            flags.append("MISSING_DOLLAR_VOLUME")
        if not flags and (market_cap < min_market_cap or avg_vol_usd < min_avg_vol_usd):
            flags.append(
                f"ILLIQUID_MICROCAP (MCap=${market_cap/1e6:.1f}M, Vol=${avg_vol_usd/1e6:.2f}M)"
            )
            prelim.append({
                "ticker": ticker,
                "gate_status": "EXCLUDED_LIQUIDITY",
                "gate_flags": flags,
                "routed": sector in SECTOR_ROUTED_TYPES,
                "beneish_m_score": None,
                "altman_z_score": None,
                "sloan_accruals": None,
                "piotroski_f_score": 0,
                "piotroski_details": {},
                "enterprise_value": None,
                "ev_ebit": None,
                "ev_ebitda": None,
                "fcf_ev": None,
                "shareholder_yield": None,
                "roic_5y_median": None,
                "wacc_est": None,
                "gp_to_assets": None,
                "margin_stability_5y": None,
                "net_debt_to_ebitda": None,
                "interest_coverage": None,
                "asset_growth_yoy": None,
                "net_dilution": None,
                "routed_metric_name": None,
                "routed_metric_value": None,
                "iv_dcf": None,
                "iv_multiple": None,
                "iv_fcf": None,
                "iv_base": None,
                "fcf_cagr_5y": None,
                "reverse_dcf_implied_g": None,
                "mos_required": None,
                "buy_ceiling_price": None,
                "strong_buy_price": None,
                "price_to_iv_ratio": None,
                "ncav_per_share": None,
                "action_signal": "HOLD_MONITOR",
                "price": price,
                "market_cap": market_cap,
                "sector": sector,
                "is_cyclical": is_cyclical,
                "momentum_6m": mom6m,
                "momentum_6m_pct_rank": mom6m_rank,
                "sma_200": sma_200,
                "shares_diluted": _nz(current_stmt.get("shares_diluted"), 1.0) if current_stmt else 1.0,
                "composite_vc_factors": {},
            })
            continue

        if flags or not current_stmt:
            if not current_stmt:
                flags.append("NO_PIT_FINANCIALS_AVAILABLE")
            prelim.append({
                "ticker": ticker,
                "gate_status": "DATA_PENDING",
                "gate_flags": flags,
                "routed": False,
                "beneish_m_score": None,
                "altman_z_score": None,
                "sloan_accruals": None,
                "piotroski_f_score": 0,
                "piotroski_details": {},
                "enterprise_value": None,
                "ev_ebit": None,
                "ev_ebitda": None,
                "fcf_ev": None,
                "shareholder_yield": None,
                "roic_5y_median": None,
                "wacc_est": None,
                "gp_to_assets": None,
                "margin_stability_5y": None,
                "net_debt_to_ebitda": None,
                "interest_coverage": None,
                "asset_growth_yoy": None,
                "net_dilution": None,
                "routed_metric_name": None,
                "routed_metric_value": None,
                "iv_dcf": None,
                "iv_multiple": None,
                "iv_fcf": None,
                "iv_base": None,
                "fcf_cagr_5y": None,
                "reverse_dcf_implied_g": None,
                "mos_required": None,
                "buy_ceiling_price": None,
                "strong_buy_price": None,
                "price_to_iv_ratio": None,
                "ncav_per_share": None,
                "action_signal": "HOLD_MONITOR",
                "price": price,
                "market_cap": market_cap,
                "sector": sector,
                "is_cyclical": is_cyclical,
                "momentum_6m": mom6m,
                "momentum_6m_pct_rank": mom6m_rank,
                "sma_200": sma_200,
                "shares_diluted": 1.0,
                "composite_vc_factors": {},
            })
            continue

        if (
            fy_hist
            and current_stmt.get("period_type") == "TTM"
            and _nz(current_stmt.get("revenue")) == _nz(fy_hist[0].get("revenue"))
            and _nz(current_stmt.get("net_income")) == _nz(fy_hist[0].get("net_income"))
        ):
            f_history = fy_hist
            prev_stmt = fy_hist[1] if len(fy_hist) > 1 else None
        else:
            f_history = [current_stmt] + [
                r for r in fy_hist if r.get("period_end_date") != current_stmt.get("period_end_date")
            ]
        f_score, f_details = calc_piotroski_f_score(f_history)

        shares = market_cap / price if market_cap > 0 and price > 0 else max(_nz(current_stmt.get("shares_diluted")), 1.0)
        cash = _nz(current_stmt.get("cash_and_equiv"))
        debt = _nz(current_stmt.get("total_debt"))
        pref = _nz(current_stmt.get("preferred_stock"))
        minority = _nz(current_stmt.get("minority_interest"))
        ev = market_cap + debt + pref + minority - cash

        rev = _nz(current_stmt.get("revenue"))
        gp = _nz(current_stmt.get("gross_profit"))
        ebit = _nz(current_stmt.get("ebit"))
        ebitda = _nz(current_stmt.get("ebitda"))
        ni = _nz(current_stmt.get("net_income"))
        cfo = _nz(current_stmt.get("cfo"))
        capex = _nz(current_stmt.get("capex"))
        sbc = _nz(current_stmt.get("stock_based_comp"))
        divs = _nz(current_stmt.get("dividends_paid"))
        buybacks = _nz(current_stmt.get("share_repurchases"))
        ta = max(_nz(current_stmt.get("total_assets")), 1.0)
        ca = _nz(current_stmt.get("current_assets"))
        tl = _nz(current_stmt.get("total_liabilities"))
        equity_book = _nz(current_stmt.get("shareholders_equity"))
        tbv = _nz(current_stmt.get("tangible_book_value"), equity_book)
        int_exp = abs(_nz(current_stmt.get("interest_expense")))

        owner_earnings = cfo - capex - sbc
        prev_debt = _nz(prev_stmt.get("total_debt"), debt) if prev_stmt else debt
        net_debt_reduction = prev_debt - debt
        sh_yield = (divs + buybacks + net_debt_reduction) / max(market_cap, 1.0)

        roics = compute_roic_series(fy_hist or [current_stmt])
        roic_med = statistics.median(roics) if roics else 0.08
        wacc_est = 0.085 + 0.025 * _clamp(beta - 1.0, -0.3, 0.8)

        margins = [
            _safe_div(_nz(r.get("ebit")), max(_nz(r.get("revenue")), 1.0), 0.0) or 0.0
            for r in (fy_hist or [current_stmt])
        ]
        margin_std = statistics.pstdev(margins) if len(margins) > 1 else 0.03
        margin_stability = max(0.0, 1.0 - margin_std * 5.0)

        net_debt_ebitda = (debt - cash) / ebitda if ebitda > 0 else 5.0
        int_cov = (ebit / int_exp) if int_exp > 0 else (20.0 if ebit > 0 else 0.0)
        asset_growth = ((ta / max(_nz(prev_stmt.get("total_assets")), 1.0)) - 1.0) if prev_stmt else 0.03
        net_dilution = ((shares / max(_nz(prev_stmt.get("shares_diluted")), 1.0)) - 1.0) if prev_stmt else 0.0

        ncav_per_share = (ca - tl) / shares

        # Sector Routing vs Standard Forensic Gate
        is_routed = sector in SECTOR_ROUTED_TYPES
        m_score = None
        z_score = None
        sloan = None
        routed_metric_name = None
        routed_metric_value = None

        if is_routed:
            gate_status = "SECTOR_ROUTED"
            flags.append(f"SECTOR_ROUTED:{sector}")
            if sector == "Financials":
                pb = market_cap / max(equity_book, 1.0)
                roe = ni / max(equity_book, 1.0)
                eq_assets = equity_book / ta
                routed_metric_name = "P/B (ROE)"
                routed_metric_value = round(pb, 3)
                flags.append(f"Bank Model: P/B={pb:.2f}x, ROE={roe*100:.1f}%, Eq/Assets={eq_assets*100:.1f}%")
                if roe < 0.04 or eq_assets < 0.05:
                    gate_status = "REJECTED_TRAP"
                    flags.append("FINANCIALS_LOW_ROE_OR_CAPITAL_TRAP")
                ev_ebit = None
                ev_ebitda = None
                fcf_ev = None
                warranted_ptbv = _clamp(roe / 0.10, 0.6, 2.2)
                iv_multiple = warranted_ptbv * (tbv / shares)
                iv_dcf = max(0.0, (ni / shares) / 0.105)
                iv_fcf = max(0.0, (divs / shares) / 0.035) if divs > 0 else iv_dcf * 0.9
                iv_base = 0.45 * iv_dcf + 0.35 * iv_multiple + 0.20 * iv_fcf
                fcf_cagr_5y = 0.05
                rev_dcf_g = None
            elif sector == "Real Estate":
                ffo = _nz(current_stmt.get("ffo"), ni + _nz(current_stmt.get("depreciation_amort")))
                p_ffo = market_cap / max(ffo, 1.0)
                ffo_payout = divs / max(ffo, 1.0)
                routed_metric_name = "P/FFO"
                routed_metric_value = round(p_ffo, 2)
                flags.append(f"REIT Model: P/FFO={p_ffo:.2f}x, FFO Payout={ffo_payout*100:.1f}%")
                if ffo <= 0 or ffo_payout > 1.15:
                    gate_status = "REJECTED_TRAP"
                    flags.append("REIT_UNCOVERED_FFO")
                ev_ebit = None
                ev_ebitda = None
                fcf_ev = ffo / max(market_cap, 1.0)
                peer_p_ffo = float(item.get("peer_median_p_ffo") or 15.0)
                target_p_ffo = min(peer_p_ffo, 16.0)
                ffo_ps = ffo / shares
                iv_multiple = target_p_ffo * ffo_ps
                iv_dcf = two_stage_dcf_per_share(max(ffo_ps * 0.85, 0.01), 0.04, 0.095, 0.025)
                iv_fcf = ffo_ps / 0.068
                iv_base = 0.45 * iv_dcf + 0.35 * iv_multiple + 0.20 * iv_fcf
                fcf_cagr_5y = 0.04
                rev_dcf_g = solve_reverse_dcf(price, ffo_ps * 0.85, 0.0, 0.095, 0.025)
            else:  # Utilities
                ev_ebitda = ev / max(ebitda, 1.0)
                div_cov = cfo / max(divs, 1.0) if divs > 0 else 2.0
                routed_metric_name = "EV/EBITDA"
                routed_metric_value = round(ev_ebitda, 2)
                flags.append(f"Utility Model: EV/EBITDA={ev_ebitda:.2f}x, Div Cov={div_cov:.2f}x")
                ev_ebit = ev / max(ebit, 1.0)
                fcf_ev = owner_earnings / max(ev, 1.0)
                iv_multiple = max(0.0, (min(12.5, ev_ebitda * 1.05) * ebitda + cash - debt) / shares)
                oe_ps = owner_earnings / shares
                iv_dcf = two_stage_dcf_per_share(max(oe_ps, ni / shares * 0.65, 0.01), 0.035, 0.085, 0.025) + (cash - debt) / shares
                iv_fcf = max(0.0, (ni / shares) / 0.075)
                iv_base = 0.45 * iv_dcf + 0.35 * iv_multiple + 0.20 * iv_fcf
                fcf_cagr_5y = 0.035
                rev_dcf_g = solve_reverse_dcf(price, max(oe_ps, 0.0), (cash - debt) / shares, 0.085, 0.025)
        else:
            beneish = calc_beneish_m_score(current_stmt, prev_stmt)
            altman = calc_altman_z_score(current_stmt, market_cap)
            sloan_res = calc_sloan_accruals(current_stmt, prev_stmt)
            m_score = beneish["m_score"]
            z_score = altman["z_score"]
            sloan = sloan_res["accruals"]

            vetoed = False
            if m_score is not None and m_score > -1.78:
                vetoed = True
                flags.append(f"BENEISH_VETO (M={m_score:.2f} > -1.78)")
            elif m_score is not None and m_score >= -2.22:
                flags.append(f"BENEISH_WARN (M={m_score:.2f})")

            if z_score is not None and z_score < 1.81:
                vetoed = True
                flags.append(f"ALTMAN_Z_VETO (Z={z_score:.2f} < 1.81)")
            elif z_score is not None and z_score <= 2.99:
                flags.append(f"ALTMAN_Z_GREY (Z={z_score:.2f})")

            if sloan is not None and sloan > 0.12:
                vetoed = True
                flags.append(f"SLOAN_ACCRUALS_VETO ({sloan:.3f} > 0.12)")
            elif sloan is not None and sloan > 0.10:
                flags.append(f"SLOAN_ACCRUALS_WARN ({sloan:.3f})")

            gate_status = "REJECTED_TRAP" if vetoed else "PASS"

            ev_ebit = (ev / ebit) if ebit > 0 else None
            ev_ebitda = (ev / ebitda) if ebitda > 0 else None
            fcf_ev = owner_earnings / max(ev, 1.0)

            # Triangulated Valuation (Section 4.1)
            oe_history = [
                _nz(r.get("cfo")) - _nz(r.get("capex")) - _nz(r.get("stock_based_comp"))
                for r in (fy_hist[:3] if fy_hist else [current_stmt])
            ]
            norm_oe = statistics.mean(oe_history) if is_cyclical else owner_earnings
            norm_oe_ps = norm_oe / shares

            fcf_cagr_5y = compute_fcf_cagr(fy_hist or [current_stmt])
            g1 = _clamp(fcf_cagr_5y, -0.15, 0.20)
            hurdle = 0.12 if (market_cap < 2_000_000_000.0 or beta > 1.3) else 0.10
            net_cash_ps = (cash - debt) / shares

            dcf_ps = dcf_cash_flow(current_stmt, fy_hist, is_cyclical, shares)
            if dcf_ps > 0:
                iv_dcf = two_stage_dcf_per_share(dcf_ps, g1, hurdle, 0.025) + net_cash_ps
            elif ebit > 0:
                iv_dcf = max(0.0, (ebit * 0.72 / shares) * 10.0 + net_cash_ps)
            else:
                iv_dcf = max(0.0, ncav_per_share)

            ebit_hist = [_nz(r.get("ebit")) for r in (fy_hist or [current_stmt])]
            norm_ebit = statistics.median(ebit_hist) if is_cyclical and ebit_hist else ebit
            peer_ev_ebit = float(item.get("peer_median_ev_ebit") or 13.5)
            hist_ev_ebit = float(item.get("hist_5y_ev_ebit") or 13.5)
            # Shrink short samples towards a conservative prior. Missing peers
            # should not cap a well-supported company history at a fixed 13.5x.
            observations=min(5,item.get("multiple_samples",0))
            peer_weight=2 if item.get("peer_median_ev_ebit") else 0
            target_mult=(2*13.5+peer_weight*_clamp(peer_ev_ebit,3.,35.)+
                         observations*_clamp(hist_ev_ebit,3.,35.))/(2+peer_weight+observations)
            if norm_ebit > 0:
                iv_multiple = max(0.0, (target_mult * norm_ebit + cash - debt) / shares)
            else:
                iv_multiple = max(0.0, ncav_per_share)

            hist_fcf_yield = float(item.get("hist_5y_fcf_yield") or 0.065)
            yield_samples=min(5,item.get("yield_samples",0))
            target_fcf_yield=(2*.065+yield_samples*_clamp(hist_fcf_yield,.03,.15))/(2+yield_samples)
            iv_fcf = max(0.0, norm_oe_ps / target_fcf_yield) if norm_oe_ps > 0 else max(0.0, iv_multiple * 0.9)

            iv_base = max(0.01, 0.45 * iv_dcf + 0.35 * iv_multiple + 0.20 * iv_fcf)
            rev_dcf_g = solve_reverse_dcf(price, dcf_ps, net_cash_ps, hurdle, 0.025)

        # Dynamic Margin of Safety
        if roic_med >= 0.15 and f_score >= 7 and beta < 1.0:
            mos = 0.25
        elif market_cap < 1_000_000_000.0 or (ncav_per_share > 0 and market_cap < 0.8 * (ca - tl)):
            mos = 0.45
        else:
            mos = 0.35

        buy_ceiling = iv_base * (1.0 - mos)
        strong_buy = iv_base * (1.0 - min(0.65, mos + 0.10))
        price_to_iv = price / max(iv_base, 0.01)

        # Magic Formula metrics
        nwc = max(0.0, ca - _nz(current_stmt.get("current_liabilities")))
        tangible_cap = max(1.0, nwc + _nz(current_stmt.get("ppe_net")))
        earnings_yield = (ebit / max(ev, 1.0)) if (not is_routed and ev > 0) else None
        roc_magic = (ebit / tangible_cap) if not is_routed else None

        # Value Composite 6 metrics (for Trending Value)
        pe_inv = ni / max(market_cap, 1.0)
        pb_inv = equity_book / max(market_cap, 1.0)
        ps_inv = rev / max(market_cap, 1.0)
        pcf_inv = cfo / max(market_cap, 1.0)
        ebitda_ev = ebitda / max(ev, 1.0)

        prelim.append({
            "ticker": ticker,
            "gate_status": gate_status,
            "gate_flags": flags,
            "routed": is_routed,
            "beneish_m_score": m_score,
            "altman_z_score": z_score,
            "sloan_accruals": sloan,
            "piotroski_f_score": f_score,
            "piotroski_details": f_details,
            "enterprise_value": round(ev, 2),
            "ev_ebit": round(ev_ebit, 3) if ev_ebit is not None else None,
            "ev_ebitda": round(ev_ebitda, 3) if ev_ebitda is not None else None,
            "fcf_ev": round(fcf_ev, 4) if fcf_ev is not None else None,
            "shareholder_yield": round(sh_yield, 4),
            "roic_5y_median": round(roic_med, 4),
            "wacc_est": round(wacc_est, 4),
            "gp_to_assets": round(gp / ta, 4),
            "margin_stability_5y": round(margin_stability, 4),
            "net_debt_to_ebitda": round(net_debt_ebitda, 3),
            "interest_coverage": round(int_cov, 2),
            "asset_growth_yoy": round(asset_growth, 4),
            "net_dilution": round(net_dilution, 4),
            "routed_metric_name": routed_metric_name,
            "routed_metric_value": routed_metric_value,
            "iv_dcf": round(iv_dcf, 2),
            "iv_multiple": round(iv_multiple, 2),
            "iv_fcf": round(iv_fcf, 2),
            "iv_base": round(iv_base, 2),
            "fcf_cagr_5y": round(fcf_cagr_5y, 4),
            "reverse_dcf_implied_g": rev_dcf_g,
            "mos_required": mos,
            "buy_ceiling_price": round(buy_ceiling, 2),
            "strong_buy_price": round(strong_buy, 2),
            "price_to_iv_ratio": round(price_to_iv, 4),
            "ncav_per_share": round(ncav_per_share, 2),
            "price": price,
            "market_cap": market_cap,
            "beta_2y": beta,
            "sector": sector,
            "is_cyclical": is_cyclical,
            "momentum_6m": mom6m,
            "momentum_6m_pct_rank": mom6m_rank,
            "sma_200": sma_200,
            "shares_diluted": shares,
            "ebit": ebit,
            "cfo": cfo,
            "ca_minus_tl": ca - tl,
            "earnings_yield": earnings_yield,
            "roc_magic": roc_magic,
            "vc_metrics": {
                "pe_inv": pe_inv,
                "pb_inv": pb_inv,
                "ps_inv": ps_inv,
                "pcf_inv": pcf_inv,
                "ebitda_ev": ebitda_ev,
                "sh_yield": sh_yield,
            },
        })

    # Cross-sectional percentile ranks across eligible (PASS + SECTOR_ROUTED) stocks
    eligible_idx = [
        i for i, r in enumerate(prelim) if r["gate_status"] in ("PASS", "SECTOR_ROUTED")
    ]

    factor_number=0
    def _assign_ranks(vals: list[float | None], higher_is_better: bool = True) -> dict[int, float]:
        nonlocal factor_number
        if rank_reference is not None:
            factor_number+=1
            scores = _frozen_scores(vals, rank_reference, str(factor_number), higher_is_better)
            return dict(zip(eligible_idx, scores, strict=True))
        ranked = _percentile_ranks(vals, higher_is_better=higher_is_better)
        return {eligible_idx[pos]: ranked[pos] for pos in range(len(eligible_idx))}

    ebit_ev_r = _assign_ranks([prelim[i]["ev_ebit"] if prelim[i]["ev_ebit"] and prelim[i]["ev_ebit"] > 0 else None for i in eligible_idx], higher_is_better=False)
    ebitda_ev_r = _assign_ranks([prelim[i]["ev_ebitda"] if prelim[i]["ev_ebitda"] and prelim[i]["ev_ebitda"] > 0 else None for i in eligible_idx], higher_is_better=False)
    fcf_ev_r = _assign_ranks([prelim[i]["fcf_ev"] for i in eligible_idx], higher_is_better=True)
    sh_y_r = _assign_ranks([prelim[i]["shareholder_yield"] for i in eligible_idx], higher_is_better=True)

    roic_spread_r = _assign_ranks([(prelim[i]["roic_5y_median"] or 0.0) - (prelim[i]["wacc_est"] or 0.09) for i in eligible_idx], higher_is_better=True)
    gpa_r = _assign_ranks([prelim[i]["gp_to_assets"] for i in eligible_idx], higher_is_better=True)
    mstab_r = _assign_ranks([prelim[i]["margin_stability_5y"] for i in eligible_idx], higher_is_better=True)

    nd_ebitda_r = _assign_ranks([prelim[i]["net_debt_to_ebitda"] for i in eligible_idx], higher_is_better=False)
    int_cov_r = _assign_ranks([prelim[i]["interest_coverage"] for i in eligible_idx], higher_is_better=True)
    asset_g_r = _assign_ranks([prelim[i]["asset_growth_yoy"] for i in eligible_idx], higher_is_better=False)
    dilut_r = _assign_ranks([prelim[i]["net_dilution"] for i in eligible_idx], higher_is_better=False)

    # Magic Formula & Trending Value cross-sectional ranks
    ey_r = _assign_ranks([prelim[i].get("earnings_yield") for i in eligible_idx], higher_is_better=True)
    roc_r = _assign_ranks([prelim[i].get("roc_magic") for i in eligible_idx], higher_is_better=True)

    vc_keys = ("pe_inv", "pb_inv", "ps_inv", "pcf_inv", "ebitda_ev", "sh_yield")
    vc_ranks = {
        k: _assign_ranks([prelim[i].get("vc_metrics", {}).get(k) for i in eligible_idx], higher_is_better=True)
        for k in vc_keys
    }

    for idx, r in enumerate(prelim):
        if r["gate_status"] in ("EXCLUDED_LIQUIDITY","DATA_PENDING"):
            r["val_score"] = 0.0
            r["qual_score"] = 0.0
            r["safety_score"] = 0.0
            r["total_score"] = 0.0
            r["magic_formula_score"] = 0.0
            r["trending_value_score"] = 0.0
            r["action_signal"] = "HOLD_MONITOR"
            continue

        if r["gate_status"] == "REJECTED_TRAP":
            r["val_score"] = 10.0
            r["qual_score"] = 10.0
            r["safety_score"] = 5.0
            r["total_score"] = round(0.15 * (r["piotroski_f_score"] / 9.0 * 100.0) + 8.5, 2)
            r["magic_formula_score"] = 0.0
            r["trending_value_score"] = 0.0
            r["action_signal"] = "EXIT_FUNDAMENTAL_BREAK"
            continue

        if r["routed"]:
            val_score = round((fcf_ev_r[idx] + sh_y_r[idx] + max(0.0, (1.1 - (r["price_to_iv_ratio"] or 1.0)) * 100.0)) / 3.0, 2)
        else:
            val_score = round((ebit_ev_r[idx] + ebitda_ev_r[idx] + fcf_ev_r[idx] + sh_y_r[idx]) / 4.0, 2)

        qual_score = round((roic_spread_r[idx] + gpa_r[idx] + mstab_r[idx]) / 3.0, 2)
        safety_score = round((nd_ebitda_r[idx] + int_cov_r[idx] + asset_g_r[idx] + dilut_r[idx]) / 4.0, 2)
        f_comp = (r["piotroski_f_score"] / 9.0) * 100.0
        total_score = round(0.40 * val_score + 0.30 * qual_score + 0.15 * f_comp + 0.15 * safety_score, 2)

        r["val_score"] = _clamp(val_score, 0.0, 100.0)
        r["qual_score"] = _clamp(qual_score, 0.0, 100.0)
        r["safety_score"] = _clamp(safety_score, 0.0, 100.0)
        r["total_score"] = _clamp(total_score, 0.0, 100.0)
        r["magic_formula_score"] = round((ey_r[idx] + roc_r[idx]) / 2.0, 2) if not r["routed"] else 0.0
        vc_composite = sum(vc_ranks[k][idx] for k in vc_keys) / len(vc_keys)
        r["trending_value_score"] = round(0.6 * vc_composite + 0.4 * r["momentum_6m_pct_rank"], 2)

        # Stage 5 Action Signal + Timing Gate
        price = r["price"]
        iv_base = r["iv_base"] or price
        buy_ceiling = r["buy_ceiling_price"] or price
        strong_buy = r["strong_buy_price"] or price
        if price <= buy_ceiling and total_score >= 60.0:
            if r["momentum_6m_pct_rank"] < 20.0 and price < r["sma_200"]:
                r["action_signal"] = "WAIT_FOR_BASE"
            elif price <= strong_buy:
                r["action_signal"] = "STRONG_BUY"
            else:
                r["action_signal"] = "ACTIONABLE_BUY"
        elif price >= iv_base * 1.35:
            r["action_signal"] = "EXIT_OVERVALUED_FULL"
        elif price >= iv_base * 1.20:
            r["action_signal"] = "TRIM_50_PERCENT"
        else:
            r["action_signal"] = "HOLD_MONITOR"

    return prelim


def filter_by_value_preset(scored_records: list[dict[str, Any]], preset: str) -> list[dict[str, Any]]:
    """Filter and sort scored stocks according to the 6 empirical strategy presets."""
    preset = preset.upper()
    eligible = [r for r in scored_records if r["gate_status"] in ("PASS", "SECTOR_ROUTED")]

    if preset == "MAGIC_FORMULA":
        pool = [
            r for r in eligible
            if (r.get("sector") or r.get("gics_sector")) not in ("Financials", "Utilities")
            and (r.get("ebit") or 0) > 0
            and (r.get("enterprise_value") or 0) > 0
        ]
        pool.sort(key=lambda r: r.get("magic_formula_score", 0.0), reverse=True)
        return pool[:30]

    if preset == "ACQUIRERS_MULTIPLE":
        pool = [
            r for r in eligible
            if not r["routed"] and r.get("ev_ebit") is not None and r["ev_ebit"] > 0
        ]
        pool.sort(key=lambda r: r["ev_ebit"])
        return pool[:30]

    if preset == "TRENDING_VALUE":
        pool = [r for r in eligible if not r["routed"]]
        pool.sort(key=lambda r: r.get("val_score", 0.0), reverse=True)
        top_value = pool[: max(1, math.ceil(len(pool) * 0.45))]
        top_value.sort(key=lambda r: r.get("momentum_6m", 0.0), reverse=True)
        return top_value[:25]

    if preset == "QUALITY_COMPOUNDER":
        pool = [
            r for r in eligible
            if (r.get("roic_5y_median") or 0.0) >= 0.15
            and (r.get("roic_5y_median") or 0.0) > (r.get("wacc_est") or 0.09) + 0.05
            and (r.get("piotroski_f_score") or 0) >= 7
            and (r.get("net_debt_to_ebitda") or 99.0) < 2.0
            and (r.get("beta_2y") or 2.0) < 1.15
        ]
        pool.sort(key=lambda r: r.get("price_to_iv_ratio") or 99.0)
        return pool

    if preset == "DEEP_VALUE_NETNET":
        pool = [
            r for r in eligible
            if r.get("ca_minus_tl") is not None
            and r["market_cap"] < 0.67 * r["ca_minus_tl"]
            and (r.get("cfo") or 0) > 0
        ]
        pool.sort(key=lambda r: r["market_cap"] / max(r.get("ca_minus_tl") or 1.0, 1.0))
        return pool

    # Default: COMPOSITE_ALPHA
    eligible.sort(key=lambda r: r.get("total_score", 0.0), reverse=True)
    return eligible


def evaluate_value_exits(
    position: dict[str, Any],
    valuation: dict[str, Any],
    current_price: float,
    total_portfolio_value: float,
    days_held: int = 0,
    roic_below_wacc_2y: bool = False,
    best_watchlist_candidate: dict[str, Any] | None = None,
    max_position_weight: float = 0.15,
) -> list[dict[str, Any]]:
    """
    Evaluate Value Exit Engine strictly in priority order EXIT-01 > EXIT-02 > EXIT-03 > EXIT-04 > EXIT-05.
    """
    alerts: list[dict[str, Any]] = []
    m_score = valuation.get("beneish_m_score")
    z_score = valuation.get("altman_z_score")
    f_score = valuation.get("piotroski_f_score")
    if valuation.get("gate_status")=="DATA_PENDING" or "NO_PIT_FINANCIALS_AVAILABLE" in valuation.get("gate_flags",[]):
        return []
    routed = valuation.get("gate_status") == "SECTOR_ROUTED"

    # Priority 1: EXIT-01 Forensic / Fundamental Break (takes strict precedence)
    triggers_01: list[str] = []
    if not routed and m_score is not None and m_score > -1.78:
        triggers_01.append(f"Beneish M-Score {m_score:.2f} > -1.78")
    if not routed and z_score is not None and z_score < 1.81:
        triggers_01.append(f"Altman Z-Score {z_score:.2f} < 1.81")
    if f_score is not None and f_score <= 3:
        triggers_01.append(f"Piotroski F-Score {f_score} <= 3")
    if roic_below_wacc_2y:
        triggers_01.append("ROIC < WACC for 2 consecutive years")

    if triggers_01:
        alerts.append({
            "priority": 1,
            "rule_code": "EXIT-01",
            "severity": "CRITICAL",
            "sell_pct": 1.0,
            "recommended_action": f"Immediate 100% Liquidation ({'; '.join(triggers_01)})",
            "snapshot": {"triggers": triggers_01, "m_score": m_score, "z_score": z_score, "f_score": f_score},
        })

    # Priority 2: EXIT-02 Valuation Overshoot
    iv_base = valuation.get("iv_base") or current_price
    p_iv = current_price / max(iv_base, 0.01)
    strategy_tag = str(position.get("strategy_tag", "COMPOSITE")).upper()
    is_deep_value = strategy_tag in ("ACQUIRERS_MULTIPLE", "NET_NET", "DEEP_VALUE_NETNET")

    if is_deep_value and p_iv >= 1.15:
        alerts.append({
            "priority": 2,
            "rule_code": "EXIT-02",
            "severity": "HIGH",
            "sell_pct": 1.0,
            "recommended_action": f"Deep Value target reached (Price/IV={p_iv:.2f}x >= 1.15x) — Full Exit",
            "snapshot": {"price_to_iv": round(p_iv, 3), "iv_base": iv_base, "current_price": current_price},
        })
    elif not is_deep_value and p_iv >= 1.35:
        alerts.append({
            "priority": 2,
            "rule_code": "EXIT-02",
            "severity": "HIGH",
            "sell_pct": 1.0,
            "recommended_action": f"Valuation extreme overshoot (Price/IV={p_iv:.2f}x >= 1.35x) — Full Exit",
            "snapshot": {"price_to_iv": round(p_iv, 3), "iv_base": iv_base, "current_price": current_price},
        })
    elif not is_deep_value and p_iv >= 1.20:
        alerts.append({
            "priority": 2,
            "rule_code": "EXIT-02",
            "severity": "HIGH",
            "sell_pct": 0.5,
            "recommended_action": f"Valuation extended (Price/IV={p_iv:.2f}x >= 1.20x) — Trim 50%",
            "snapshot": {"price_to_iv": round(p_iv, 3), "iv_base": iv_base, "current_price": current_price},
        })

    # Priority 3: EXIT-03 Mechanical 12-Month Quant Rebalance
    quant_basket = strategy_tag in ("MAGIC_FORMULA", "ACQUIRERS_MULTIPLE", "TRENDING_VALUE")
    total_score = valuation.get("total_score") or 50.0
    if quant_basket and days_held >= 365 and total_score < 65.0:
        alerts.append({
            "priority": 3,
            "rule_code": "EXIT-03",
            "severity": "SCHEDULED",
            "sell_pct": 1.0,
            "recommended_action": f"12M Rebalance Due (held {days_held}d, score {total_score:.1f} dropped out of top tier)",
            "snapshot": {"days_held": days_held, "total_score": total_score},
        })

    # Priority 4: EXIT-04 Opportunity Cost Swap
    if best_watchlist_candidate:
        irr_a = max(-0.20, (iv_base / max(current_price, 0.01)) ** (1.0 / 3.0) - 1.0)
        cand_iv = best_watchlist_candidate.get("iv_base") or 0.0
        cand_px = best_watchlist_candidate.get("price") or 1.0
        irr_b = max(-0.20, (cand_iv / max(cand_px, 0.01)) ** (1.0 / 3.0) - 1.0)
        qual_a = valuation.get("qual_score") or 0.0
        qual_b = best_watchlist_candidate.get("qual_score") or 0.0
        if (irr_b - irr_a) >= 0.06 and qual_b >= qual_a:
            alerts.append({
                "priority": 4,
                "rule_code": "EXIT-04",
                "severity": "MEDIUM",
                "sell_pct": 1.0,
                "recommended_action": (
                    f"Opportunity Swap -> {best_watchlist_candidate['ticker']} "
                    f"(IRR advantage +{(irr_b - irr_a)*100:.1f}%, Qual {qual_b:.0f} >= {qual_a:.0f})"
                ),
                "snapshot": {"irr_a": round(irr_a, 4), "irr_b": round(irr_b, 4), "swap_ticker": best_watchlist_candidate["ticker"]},
            })

    # Priority 5: EXIT-05 Single-Position Concentration Risk Cap
    pos_value = float(position.get("shares_held", 0.0)) * current_price
    weight = pos_value / max(total_portfolio_value, 1.0)
    if weight > max_position_weight and not any(a["rule_code"] in ("EXIT-01", "EXIT-02") for a in alerts):
        target_trim_pct = round(max(0.10, (weight - 0.12) / weight), 2)
        alerts.append({
            "priority": 5,
            "rule_code": "EXIT-05",
            "severity": "RISK_CAP",
            "sell_pct": target_trim_pct,
            "recommended_action": f"Position weight {weight*100:.1f}% > {max_position_weight*100:.0f}% cap — Trim back to 12%",
            "snapshot": {"weight_pct": round(weight * 100, 2), "cap_pct": round(max_position_weight * 100, 2)},
        })

    alerts.sort(key=lambda a: a["priority"])
    return alerts
