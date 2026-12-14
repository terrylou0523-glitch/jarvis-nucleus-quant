import numpy as np
import pandas as pd
import pytest
from review12 import OUT, decide, reports, validate
from vintage import release


def test_date_is_strict():
    t = reports()
    assert release(t, "2007-08-31")["asof"] == "2007-03-31"
    assert release(t, "2007-09-04")["asof"] == "2007-06-30"
    assert release(t, "2019-05-30")["asof"] == "2018-12-31"
    assert release(t, "2019-05-31")["asof"] == "2019-03-31"
    with pytest.raises(ValueError):
        release(t, "2004-11-22")


def test_edge_cases():
    d = reports()
    assert sum(d.grouped > 0) == 3 and (d.grouped // d.edge).sum() == 3
    x = pd.read_csv(OUT / "vintage/reports_used.csv")
    assert (
        x.screened.sum() == 90000
        and x.eligible.sum() == 88341
        and x.public.nunique() == 60
    )
    assert len(pd.read_csv(OUT / "vintage/claims.csv").asset.unique()) == 18


def test_no_confidence_from_high_recent_return():
    z = validate()
    assert len(z) == 260 and not decide(z).passed.all()
    n = z[
        (z.scope != "chain")
        & (z.period == "linked")
        & (z.code == "C06-50")
        & (z.bps == 25)
    ]
    assert n.hits.eq(0).all() and n.windows.eq(145).all()
    assert np.all(n.cagr < 0)
