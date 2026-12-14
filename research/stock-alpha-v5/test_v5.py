import unittest
import numpy as np
import pandas as pd
from panel import asof_signals
from revised import pairs
from study import holm, groups, net, stage


class Timing(unittest.TestCase):
    def test_actual_calendar_and_staleness(self):
        # Day 61 exactly. The previous quarter must expire, even without new holdings.
        x = pd.DataFrame(
            dict(
                ticker=["A"] * 4,
                signal=pd.to_datetime(
                    ["2024-05-30", "2024-05-31", "2024-06-01", "2024-06-02"]
                ),
                member_since=pd.Timestamp("2019-01-01"),
            )
        )
        flow = pd.DataFrame(
            dict(
                ticker=["A"],
                available_on=[pd.Timestamp("2024-03-01")],
                period_end=[pd.Timestamp("2023-12-31")],
                prior_holders=[20],
                breadth=[0.10],
            )
        )
        earn = pd.DataFrame(
            dict(
                ticker=["A", "A"],
                filed=pd.to_datetime(["2024-04-30", "2024-05-31"]),
                end=pd.to_datetime(["2024-03-31", "2024-04-30"]),
                accel=[0.2, np.nan],
            )
        )
        p = asof_signals(x, flow, earn)
        np.testing.assert_allclose(
            p.flow, [0.1, np.nan, np.nan, np.nan], equal_nan=True
        )
        np.testing.assert_allclose(p.accel, [0.2, 0.2, np.nan, np.nan], equal_nan=True)

    def test_fixed_fiscal_period(self):
        x = pd.DataFrame(
            dict(
                ticker=["A"] * 4,
                period=["Next Quarter"] * 3 + ["Current Quarter"],
                date=pd.to_datetime(
                    ["2024-01-01", "2024-01-02", "2024-01-03", "2024-02-01"]
                ),
                period_end_date=pd.to_datetime(
                    ["2024-03-31", "2024-06-30", "2024-03-31", "2024-03-31"]
                ),
                consensus=[1.0, 100.0, 0.3, 1.2],
                count=[5, 5, 5, 5],
            )
        )
        self.assertAlmostEqual(pairs(x).iloc[0].rate, 0.2)
        x.loc[0, "count"] = 4
        self.assertTrue(pd.isna(pairs(x).iloc[0].rate))

    def test_group_and_cost(self):
        z = pd.DataFrame(
            dict(
                ticker=[f"S{i:02d}" for i in range(50)],
                accel=0.0,
                ret=0.02,
                no_entry=False,
            )
        )
        self.assertIsNone(groups(z.iloc[:-1], "accel"))
        h = groups(z, "accel")
        self.assertEqual(set(h.ticker[h.high]), set(z.ticker.tail(10)))
        self.assertEqual(h.low.sum(), 10)
        self.assertAlmostEqual(net(h, 0.001), 1.02 * 0.999 / 1.001 - 1)
        h["no_entry"] = True
        self.assertEqual(net(h, 0.001), 0)

    def test_family(self):
        np.testing.assert_allclose(holm([1, 0.016, 0.01, 0.7]), [1, 0.048, 0.04, 1])
        self.assertEqual(
            [stage(x) for x in ["2018-12", "2019-01", "2022-12", "2023-01"]],
            ["early", "repeat", "repeat", "holdout"],
        )


if __name__ == "__main__":
    unittest.main()
