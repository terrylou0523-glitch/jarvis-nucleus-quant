import numpy as np
import pandas as pd
import pytest
from sleeves import Fund, mean_fund, scaled
from summary10 import validate
from transfer import prices_to_returns, ranks, release


def test_late_filing_ignored():
    book = pd.DataFrame(
        {
            "asset": list(range(500)) * 2,
            "dt": ["2025-09-30"] * 500 + ["2025-12-31"] * 500,
        }
    )
    book["public"] = np.where(book.dt > "2025-11-01", "2026-02-27", "2025-11-27")
    book["qd"] = book.dt
    assert release(book, "2026-02-27").qd.unique().tolist() == ["2025-09-30"]
    assert release(book, "2026-03-02").qd.unique().tolist() == ["2025-12-31"]
    with pytest.raises(ValueError):
        release(book, "2025-11-27")


def test_nontrading_resume():
    x = np.array([[2.0], [np.nan], [3.0], [3.3]])
    simple, held = prices_to_returns(x)
    assert (
        np.isnan(simple[1:3]).all()
        and held[2, 0] == 0.5
        and np.isclose(held[3, 0], 0.1)
    )


def test_gates_ties():
    t = np.arange(60)
    q = np.full((20, 60), 8.0)
    q[-1, 0] = 4.99
    q[-1, 1] = 5.0
    q[:4, 2] = np.nan
    r = np.full((252, 60), 0.001)
    r[-21, 3] = np.nan
    r[:13, 4] = np.nan
    result, view = ranks(r, q, t, t)
    assert set(t) - set(view.index) == {0, 2, 3, 4}
    assert result["M500"][0] == 1 and len(result["safe"]) == 12


def test_capital_weighted_combination():
    def fund(a):
        n = np.asarray(a)
        return Fund(0, len(a), n, n, n * 0.0, n * 0.0, n * 0.0, {})

    z = mean_fund(fund([2.0, 2.0]), fund([1.0, 2.0]))
    assert list(z.nav) == [1.5, 2.0] and np.isclose(z.ret[1], 1 / 3)
    assert not np.isclose(z.ret[1], 0.5)


def test_order_does_not_change():
    x = {9: ({4: 1 / 12, 3: 1 / 12}, True)}
    z = scaled(x, 0.9)
    assert list(z[9][0]) == [4, 3] and z[9][0][3] == 0.075 and x[9][0][3] == 1 / 12


def test_reports():
    assert len(validate()) == 103
