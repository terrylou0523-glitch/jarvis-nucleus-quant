"""Explanatory monthly risk exposures only. No entry decisions or tuning."""

from __future__ import annotations

import argparse
import hashlib
import io
import zipfile
from pathlib import Path

import numpy as np
import pandas as pd
from compare15 import ROOT, histories
from scipy.stats import t as student

FILES = {
    "F-F_Research_Data_5_Factors_2x3_CSV.zip": "d261c5ca313a95388bd06ccbd619ab2ea89e903460542ae7b3afe1ee8e4a9422",
    "F-F_Momentum_Factor_CSV.zip": "ea83a1f0152077a624330ebe273e38b7e2c817c51950acf5365fd299b25ac60b",
}
TERMS = ["Mkt-RF", "SMB", "HML", "RMW", "CMA", "Mom"]
MODELS = {"market": TERMS[:1], "six": TERMS}
LAST = "2026-10"
RESULTS = ROOT / "exposure.csv"
LAG = 6


def factors(folder):
    frames = []
    for name, digest in FILES.items():
        raw = Path(folder, name).read_bytes()
        if hashlib.sha256(raw).hexdigest() != digest:
            raise ValueError(
                f"Changed source vintage: {name}. See strategy-v15/README.md"
            )
        with zipfile.ZipFile(io.BytesIO(raw)) as f:
            lines = f.read(f.namelist()[0]).decode("latin-1").splitlines()
        headers = next(line for line in lines if line.strip().startswith(","))
        cols = ["month"] + [s.strip() for s in headers.split(",")[1:]]
        items = [
            row.split(",") for row in lines if row[:6].isdigit() and row[6:7] == ","
        ]
        values = pd.DataFrame(items, columns=cols).set_index("month").astype(float)
        values.index = pd.to_datetime(values.index, format="%Y%m").to_period("M")
        assert values.index.is_unique and values.index.is_monotonic_increasing
        assert str(values.index[-1]) == LAST
        frames.append(values / 100)
    combined = frames[0].join(frames[1], how="left")
    dates = pd.period_range("1995-01", LAST, freq="M")
    ret = combined.loc[dates, TERMS + ["RF"]]
    assert np.isfinite(ret.to_numpy()).all() and ret.abs().max().max() < 0.8
    return ret


def regress(y, f):
    """OLS plus Bartlett HAC. Independently check the coefficient covariance with QR."""
    y = np.asarray(y, float)
    x = np.column_stack([np.ones(len(y)), f])
    n, k = x.shape
    if n < 60 or np.linalg.matrix_rank(x) != k:
        raise ValueError("Insufficient monthly observations or singular factor panel")
    beta = np.linalg.lstsq(x, y, rcond=None)[0]
    e = y - x @ beta
    scores = x * e[:, None]
    meat = scores.T @ scores
    for h in range(1, LAG + 1):
        cross = scores[h:].T @ scores[:-h]
        meat += (1.0 - h / (LAG + 1)) * (cross + cross.T)
    bread = np.linalg.inv(x.T @ x)
    cov = (bread @ meat @ bread) * (n / (n - k))

    # The intercept is also a weighted sum of residuals, using the QR inverse
    # and a seven-month box filter whose autocorrelation is the Bartlett kernel.
    q, r = np.linalg.qr(x, mode="reduced")
    mapping = np.linalg.solve(r, q.T)
    check = mapping @ y
    shock = (y - x @ check) * mapping[0]
    smoothed = np.convolve(shock, np.ones(LAG + 1), "full")
    variance = smoothed @ smoothed / (LAG + 1) * n / (n - k)
    np.testing.assert_allclose(check, beta, rtol=1e-8, atol=1e-12)
    np.testing.assert_allclose(variance, cov[0, 0], rtol=1e-8, atol=1e-16)
    se = np.sqrt(cov[0, 0])
    t_stat = beta[0] / se
    prob = 2 * student.sf(abs(t_stat), n - k)
    z = student.ppf(0.975, n - k)
    return {
        "alpha_annual": 12 * beta[0],
        "se_annual": 12 * se,
        "low": 12 * (beta[0] - z * se),
        "high": 12 * (beta[0] + z * se),
        "t": t_stat,
        "p": prob,
        "p202": min(1.0, 202 * prob),
        "p576": min(1.0, 576 * prob),
        "r2": 1.0 - e @ e / np.sum((y - y.mean()) ** 2),
        "alpha_diff": 12 * abs(check[0] - beta[0]),
        "variance_diff": abs(variance - cov[0, 0]),
        **dict(zip(f.columns, beta[1:], strict=True)),
    }


def monthly(idx, paths):
    periods = pd.to_datetime(idx).to_period("M")
    nav = pd.DataFrame(paths, index=periods)
    calendar = pd.period_range(periods[0], periods[-1], freq="M")
    closing = nav.groupby(level=0).last()
    assert closing.index.equals(calendar) and (closing > 0).all().all()
    return closing.pct_change(fill_method=None).iloc[1:].loc[:LAST]


def analyse(panel):
    for key, period, bps, idx, _, _, _, paths in histories():
        r = monthly(idx, paths)
        panel_month = panel.loc[r.index]
        excess = r.sub(panel_month.RF, axis=0)
        excess["relative"] = r.p10 - r.regime
        for spec, names in MODELS.items():
            coefs = {}
            for book in excess.columns:
                row = {
                    "scope": key,
                    "period": period,
                    "bps": bps,
                    "spec": spec,
                    "book": book,
                    "from": str(r.index[0]),
                    "through": str(r.index[-1]),
                    "months": len(r),
                    "status": "short" if len(r) < 60 else "estimated",
                }
                if len(r) >= 60:
                    params = regress(excess[book].to_numpy(), panel_month[names])
                    coefs[book] = params["alpha_annual"]
                    row.update(params)
                yield row
            if coefs:
                assert abs(coefs["p10"] - coefs["regime"] - coefs["relative"]) < 1.0e-11


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path)
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args()
    values = pd.DataFrame(analyse(factors(args.folder)))
    assert len(values) == 576
    if args.write:
        values.to_csv(RESULTS, index=False, float_format="%.14g")
    pd.testing.assert_frame_equal(
        pd.read_csv(RESULTS), values, rtol=1.0e-9, atol=1.0e-12
    )
    print("Verified", len(values), "cells", values.status.value_counts().to_dict())
