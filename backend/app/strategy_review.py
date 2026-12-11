"""Forward-only, paired comparisons with a benchmark on the same observed sessions."""

import numpy as np


def paired_review(portfolio, benchmark):
    left = np.array([p[1] for p in portfolio["curve_pts"]], dtype=float)
    right = np.array([p[1] for p in benchmark["curve_pts"]], dtype=float)
    count = len(left) - 1
    result = dict(
        sessions=count,
        closed_trades=portfolio["closed_count"],
        benchmark=benchmark["strategy_mode"],
        min_sessions=252,
        min_closed_trades=30,
        target_return_gain_pp=2.0,
        target_relative_drawdown_reduction=0.20,
        status="COLLECTING",
    )
    if count < 252 or portfolio["closed_count"] < 30 or benchmark["closed_count"] < 30:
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
    base_dd = benchmark["max_drawdown_pct"]
    relative_dd = 1 - portfolio["max_drawdown_pct"] / base_dd if base_dd > 0 else None
    interval = np.quantile(samples, [0.025, 0.975]).round(3).tolist()
    cost_ok = portfolio["double_cost_return_pct"] > benchmark["double_cost_return_pct"]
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
        and cost_ok,
    }
