from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest
from check_accounts import audit
from evaluate import tag
from payout import HERE, adjusted, mult, register
from test_engine import tiny


def position(n=25):
    p = tiny(n)
    p.lookup = {v: i for i, v in enumerate(p.ids)}
    p.tradeable[1:, 0] = False
    p.returns[1:, 0] = np.nan
    event = SimpleNamespace(
        gross_recovery=1.05,
        evidence_by=p.days[5],
        quote_by=p.days[6],
        evidence="filings",
        ratio=0.5,
        basis="equity_or_mixed",
    )
    return p, {tag(1): event}


def test_cash_stays_unavailable_and_fee_paid_once():
    p, r = position()
    x, details = adjusted(p, "ML06J", 2000, 2000, 25, r)
    assert details[0]["day"] == p.days[20]
    assert np.allclose(x.cash[:20], 0)
    assert x.nav[20] == pytest.approx((5 + 1.05 * 0.9975) / (6 * 1.0025))
    assert x.nav[-1] == pytest.approx(x.nav[20])
    assert np.isnan(p.returns[20, 0])
    assert audit(p, "ML06J", 2000, 2000, 25, x, r)["redemptions"] == 1


def test_do_not_count_a_post_close_return_twice():
    p, r = position()
    p.returns[1, 0] = 0.05
    r[tag(1)].gross_recovery = 1
    x, _ = adjusted(p, "ML06J", 2000, 2000, 0, r)
    assert x.nav[-1] == pytest.approx((5 + 1.05) / 6)
    assert x.nav[1] == pytest.approx(x.nav[-1])


@pytest.mark.parametrize("field", ["quote_by", "evidence_by"])
def test_evidence_must_predate_the_release(field):
    p, r = position()
    setattr(r[tag(1)], field, p.days[20])
    x, details = adjusted(p, "ML06J", 2000, 2000, 0, r, fallback=0)
    assert details[0]["source"] == "unverified"
    assert x.nav[-1] == pytest.approx(5 / 6)


def test_short_window_no_future_information():
    p, r = position(7)
    x, log = adjusted(p, "ML06J", 2000, 2000, 0, r, fallback=0.7)
    assert log[0]["source"] == "unverified"
    assert x.nav[-1] == pytest.approx(5.7 / 6)


def test_interruption_ends_before_twenty_sessions():
    p, r = position()
    p.tradeable[19:, 0] = True
    x, log = adjusted(p, "ML06J", 2000, 2000, 0, r)
    assert not log
    assert x.nav[-1] == pytest.approx(1)


def test_filings_and_coverage():
    terms = register()
    refs = pd.read_csv(HERE / "evidence.csv")
    assert refs.document.is_unique and refs.sha256.str.fullmatch("[a-f0-9]{64}").all()
    assert refs.url.str.startswith("https://www.sec.gov/Archives/edgar/data/").all()
    assert {k: v.source_count for k, v in terms.items()} == refs.groupby(
        "security"
    ).size().to_dict()
    assert {k: v.evidence_by for k, v in terms.items()} == refs.groupby(
        "security"
    ).filed.max().to_dict()
    assert (
        len(terms) == 145
        and sum(r.evidence == "filings" for r in terms.values()) == 143
    )
    assert (
        sum(r.used_for_ml12j and r.evidence == "filings" for r in terms.values()) == 82
    )
    assert mult(None, "2000-01-01", 0.0, "filings") == (0.0, "unverified")


def test_reproduced_totals_and_release_dates():
    whole = 0
    terms = register()
    for ver in (8, 9):
        out = HERE / "out"
        test = pd.read_csv(out / f"results_v{ver}.csv")
        assert len(test) == 90
        eq = pd.read_csv(out / f"equity_v{ver}_25.csv.gz")
        t = test[
            (test.era == "linked")
            & (test.bps == 25)
            & (test.unverified_recovery == 0.7)
        ]
        for row in t.itertuples():
            assert eq[row.code].iloc[-1] == pytest.approx(1 + row.total, rel=1e-9)
        payments = pd.read_csv(out / f"payments_v{ver}.csv")
        full = payments[payments.era == "linked"]
        assert all(terms[r.security].release == r.day for r in full.itertuples())
        assert np.allclose(full.net, full.gross * 0.9975)
        whole += len(full)
    assert whole == 377
