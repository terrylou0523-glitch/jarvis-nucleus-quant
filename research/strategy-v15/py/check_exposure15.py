"""Optional independent verification via statsmodels. Supply the two archived files."""

import sys
from pathlib import Path

import numpy as np
import pandas as pd
from compare15 import histories
from exposure15 import LAST, MODELS, RESULTS, factors
from statsmodels.regression.linear_model import OLS


def verify(folder):
    stored = pd.read_csv(RESULTS).set_index(["scope", "period", "bps", "spec", "book"])
    panel = factors(folder)
    total = 0
    err = 0.0
    for key, period, bps, idx, _, _, _, paths in histories():
        dates = pd.DatetimeIndex(idx)
        ends = dates.month.to_numpy()
        select = np.flatnonzero(np.r_[ends[:-1] != ends[1:], True])
        pick = select[dates[select].to_period("M") <= pd.Period(LAST)]
        use = panel.loc[dates[pick[1:]].to_period("M")]
        responses = {
            code: path[pick[1:]] / path[pick[:-1]] - 1 - use.RF.to_numpy()
            for code, path in paths.items()
        }
        responses["relative"] = responses["p10"] - responses["regime"]
        for tag, terms in MODELS.items():
            x = use[terms].copy()
            x.insert(0, "intercept", 1.0)
            for name, values in responses.items():
                expected = stored.loc[(key, period, bps, tag, name)]
                assert expected.months == len(values)
                if len(values) < 60:
                    assert expected.status == "short" and pd.isna(expected.alpha_annual)
                    continue
                fit = OLS(values, x.to_numpy()).fit(
                    cov_type="HAC",
                    cov_kwds={"maxlags": 6, "use_correction": True},
                    use_t=True,
                )
                observed = np.r_[
                    12 * fit.params[0],
                    12 * fit.bse[0],
                    12 * fit.conf_int()[0],
                    fit.pvalues[0],
                    fit.rsquared,
                    fit.params[1:],
                ]
                recorded = expected[
                    ["alpha_annual", "se_annual", "low", "high", "p", "r2", *terms]
                ].to_numpy(float)
                err = max(err, np.abs(recorded - observed).max())
                np.testing.assert_allclose(
                    recorded, observed, atol=1.0e-10, rtol=1.0e-9
                )
                total += 1
    print(total, "estimates and HAC intervals verified. Max absolute difference", err)
    assert total == 432


if __name__ == "__main__":
    verify(Path(sys.argv[1]))
