"""Forward-only, paired comparisons with a benchmark on the same observed sessions."""

import numpy as np


def _drawdown(levels):
    return round(float(np.max(1-levels/np.maximum.accumulate(levels)))*100, 4)


def _gain(curve):
    return float(100*(curve[-1]/curve[0]-1))


def paired_review(portfolio, benchmark, stressed=None, stressed_benchmark=None):
    """Paired forward assessment. The split at observation 190 is fixed before collection."""
    series = [portfolio, benchmark]
    if stressed is not None and stressed_benchmark is not None:
        series.extend([stressed, stressed_benchmark])
    dates = [x[0] for x in portfolio["curve_pts"]]
    count = max(0, len(dates)-1)
    result = dict(
        sessions=count,
        closed_trades=portfolio["closed_count"],
        benchmark_closed_trades=benchmark["closed_count"],
        benchmark=benchmark["strategy_mode"],
        min_sessions=252,
        min_closed_trades=30,
        target_return_gain_pp=2.0,
        target_relative_drawdown_reduction=0.20,
        status="COLLECTING", reasons=[], meets_research_thresholds=False,
        holdout_sessions=max(0, count-189), min_holdout_sessions=63,
    )
    reasons = result["reasons"]
    if not dates or dates != sorted(set(dates)) or any(
        [p[0] for p in port["curve_pts"]] != dates for port in series
    ):
        return {**result, "status":"DATA_HOLD", "reasons":["DATE_MISMATCH"]}
    values = [np.asarray([p[1] for p in port["curve_pts"]],dtype=float) for port in series]
    if any(not np.isfinite(v).all() or (v<=0).any() for v in values):
        return {**result, "status":"DATA_HOLD", "reasons":["INVALID_EQUITY"]}
    if any(p.get("stale_marks") or p.get("missing_marks") for p in series):
        return {**result, "status":"DATA_HOLD", "reasons":["STALE_MARKS"]}
    left, right = values[:2]
    result.update(net_gain_pp=round(_gain(left)-_gain(right),3),
                  drawdown_change_pp=round(_drawdown(left)-_drawdown(right),3))
    if count < 252:
        reasons.append("SESSIONS")
    if min(portfolio["closed_count"],benchmark["closed_count"]) < 30:
        reasons.append("CLOSED_TRADES")
    if len(series)!=4:
        reasons.append("COST_CURVE")
    else:
        result["stress_gain_pp"]=round(_gain(values[2])-_gain(values[3]),3)
    if count >= 252 and len(series)==4:
        holdout=[v[189:] for v in values]
        exits=[sum(1 for t in p.get("trade_ledger",[]) if t["action"]=="SELL_EXIT"
                   and dates[189]<t["trade_date"]<=dates[-1]) for p in series]
        result.update(holdout_start=dates[190], holdout_exits=exits,
                      holdout_gain_pp=round(_gain(holdout[0])-_gain(holdout[1]),3),
                      holdout_stress_pp=round(_gain(holdout[2])-_gain(holdout[3]),3),
                      holdout_drawdown_pp=round(_drawdown(holdout[0])-_drawdown(holdout[1]),3))
        if not min(exits):
            reasons.append("HOLDOUT_EXITS")
    if reasons:
        return result
    r, b = np.diff(np.log(left)), np.diff(np.log(right))

    def annualized(log_returns):
        return 100 * np.expm1(np.mean(log_returns) * 252)

    annual_gain = float(annualized(r) - annualized(b))
    # Resample the same contiguous 20-session blocks for both portfolios.
    rng = np.random.default_rng(72)
    count_blocks = (count + 19) // 20
    starts = rng.integers(0, count, size=(1000, count_blocks))
    index = ((starts[:, :, None] + np.arange(20)) % count).reshape(1000, -1)[:, :count]
    samples = 100 * (
        np.exp(r[index].mean(axis=1) * 252) - np.exp(b[index].mean(axis=1) * 252)
    )
    base_dd = _drawdown(right)
    relative_dd = 1 - _drawdown(left) / base_dd if base_dd > 0 else None
    interval = np.quantile(samples, [0.025, 0.975]).round(3).tolist()
    cost_ok = result["stress_gain_pp"]>0 and result["holdout_stress_pp"]>0
    return {
        **result,
        "status": "REVIEW",
        "annualized_gain_pp": round(annual_gain, 3),
        "relative_drawdown_reduction": relative_dd,
        "paired_95pct_interval_pp": interval,
        "meets_research_thresholds": annual_gain >= 2
        and relative_dd is not None
        and relative_dd >= 0.2
        and interval[0] > 0
        and result["holdout_gain_pp"] > 0
        and result["holdout_drawdown_pp"] <= 0
        and cost_ok,
    }
