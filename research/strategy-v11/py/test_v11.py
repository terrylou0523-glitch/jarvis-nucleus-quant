from types import SimpleNamespace as Data

import numpy as np
import pandas as pd
from exits import SPECS, next_order, price_out, simulate
from quotes11 import quality, rolling
from review11 import validate


def fake():
    dates = pd.bdate_range("2019-12-31", periods=30)
    p = Data(
        days=dates.strftime("%Y-%m-%d").tolist(),
        spy=6,
        labels=list("ABCDEF") + ["SPY"],
        ypos={2020: np.arange(1, 30)},
        signals={1: dict(bull=True, M=list(range(6)), C=list(range(6)))},
        returns=np.zeros((30, 7)),
        tradeable=np.ones((30, 7), bool),
        bills=np.zeros(30),
        above={50: np.ones((30, 6), bool)},
        sufficient={50: np.ones((30, 6), bool)},
    )
    return p


def test_exact_slope_and_missing():
    r = np.full((89, 4), 0.001)
    r[0, 1] = np.nan
    r[:, 2] = -0.001
    r[:, 3] = 0.0
    z = quality(r)
    assert np.isclose(z[0], 1.001**252 - 1) and np.isnan(z[1:]).all()


def test_mean_requires_full_window():
    x = np.arange(55.0)[:, None]
    f = np.ones_like(x, bool)
    f[2, 0] = False
    above, ok = rolling(x, f, 50)
    assert not ok[51, 0] and above[52, 0] and ok[52, 0]


def test_missing_data_does_not_manufacture_sale():
    p = fake()
    p.sufficient[50][5, 1] = False
    p.above[50][5, 1] = False
    assert next_order(p, 6, SPECS["C06-50"], {1: 1}, True) is None


def test_close_then_next_day_fills_and_no_reentry():
    p = fake()
    p.above[50][3, 0] = False
    p.returns[4:, 0] = 1.0
    x, s = simulate(p, SPECS["M06-50"], 2020, 2020, 0, {}, detail=True)
    assert np.allclose(x.nav[:3], 1.0) and np.allclose(x.nav[3:], 7.0 / 6)
    assert s.sales[0][:2] == (4, 0) and len(s.sales) == 1
    late, _ = simulate(p, SPECS["M06-50"], 2020, 2020, 0, {}, fixed=s.orders, delay=1)
    assert np.isclose(late.nav[-1], 1.5)


def test_bear_priority_and_idle_sleeve():
    p = fake()
    p.above[50][0, 0] = False
    p.signals[5] = dict(bull=False)
    p.above[50][4, 1] = False
    x, s = simulate(p, SPECS["M06-50"], 2020, 2020, 0, {}, detail=True)
    assert np.isclose(x.cash[0], 1 / 6) and np.isclose(x.cash[-1], 0.75) and not s.sales


def test_halt_no_new_trade_and_receipt():
    p = fake()
    p.tradeable[3:, 0] = False
    p.tradeable[1, 1] = False
    p.signals[4] = dict(bull=False)
    proof = {
        ("A", p.days[2]): Data(
            evidence="filings", evidence_by=p.days[6], ratio=0.0, gross_recovery=1.2
        )
    }
    x, s = simulate(p, SPECS["M06-50"], 2020, 2020, 0, proof, detail=True)
    assert np.allclose(x.nav[:21], 1.0) and np.isclose(x.nav[-1], 1.0 + 0.2 / 6)
    assert (
        s.receipts[0]["days"] == 20
        and s.receipts[0]["verified"]
        and s.blocked == [(p.days[1], "B")]
    )


def test_filing_and_quote_strictly_earlier():
    note = Data(
        evidence="filings",
        evidence_by="2019-03-05",
        ratio=1.0,
        quote_by="2019-03-06",
        gross_recovery=1.1,
    )
    assert price_out(note, "2019-03-06", 0.7) == (0.7, False)
    assert price_out(note, "2019-03-07", 0.7) == (1.1, True)
    note.evidence_by = "2019-03-07"
    assert price_out(note, "2019-03-07", 0.0) == (0.0, False)


def test_published():
    assert len(validate()) >= 286
