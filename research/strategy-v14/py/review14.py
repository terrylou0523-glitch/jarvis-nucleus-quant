"""Recompute published metrics from daily wealth, with no original market files or engine."""

from pathlib import Path

import numpy as np
import pandas as pd

HOME = Path(__file__).resolve().parents[1]
MODELS = {"R10", "R20", "P10", "P20"}


def evidence(home):
    additions = pd.read_csv(home / "additional.csv")
    docs = pd.read_csv(home / "evidence.csv")
    assert docs.key.is_unique and docs.sha256.str.fullmatch("[0-9a-f]{64}").all()
    assert docs.url.str.startswith("https://www.sec.gov/Archives/edgar/data/").all()
    labels = docs.set_index("key").public
    assert not additions.duplicated(["asset", "last_session"]).any()
    for r in additions.itertuples():
        if r.evidence == "incomplete":
            assert pd.isna(r.gross_recovery) and pd.isna(r.evidence_by)
            continue
        assert r.evidence == "filings" and r.gross_recovery > 0
        assert max(labels[x] for x in r.source.split()) == r.evidence_by < r.release
        if r.ratio:
            assert r.last_session < r.quote_by < r.release
    return additions


def period_check(folder, period, models, ledger):
    def get(suffix):
        return pd.read_csv(folder / (period + "_" + suffix))

    g = get("grid.csv")
    nav = get("equity.csv.gz")
    annual = get("annual.csv")
    assert not g.duplicated(["code", "bps"]).any()
    assert (
        nav.date.is_unique
        and nav.date.is_monotonic_increasing
        and len(nav.columns) == len(g) + 1
    )
    for cost in (10, 25, 50):
        assert set(g[g.bps.eq(cost)].code) == models
    orders = get("orders.csv")
    assert (orders.signal < orders.trade).all() and orders.bps.eq(25).all()
    assert (
        not orders.duplicated(["code", "trade"]).any()
        and orders.trade.isin(nav.date).all()
    )
    sampling = get("resampling.csv")
    assert sampling.repetitions.eq(50000).all() and sampling.length.eq(63).all()
    for item in ("target", "excess"):
        assert np.allclose(
            sampling[item + "_p202"],
            np.minimum(1.0, sampling[item + "_p"] * 202),
            atol=1e-8,
        )
    rows = []
    for r in g.itertuples():
        col = r.code if r.bps == 0 else f"{r.code}_{r.bps}"
        x = nav[col]
        assert (
            x.gt(0).all()
            and r.days == len(x)
            and r.start == nav.date.iloc[0]
            and r.end == nav.date.iloc[-1]
        )
        years = (pd.Timestamp(r.end) - pd.Timestamp(r.start)).days / 365.2425
        cagr = x.iloc[-1] ** (1 / years) - 1
        assert abs(r.cagr - cagr) < 1.0e-9 and abs(x.iloc[-1] - 1 - r.total) < 1.0e-7
        draw = (1 - x / x.cummax().clip(lower=1.0)).max()
        # The official maximum can also observe the peak just before paying costs.
        assert -1.0e-9 < r.drawdown - draw <= 2 * r.bps / 1.0e4 + 1.0e-9
        v = x.groupby(nav.date.str[:4]).last()
        yr = annual[annual.code.eq(r.code) & annual.bps.eq(r.bps)]
        assert v.index.astype(int).tolist() == yr.year.tolist()
        np.testing.assert_allclose(
            v / v.shift(1, fill_value=1.0) - 1, yr.ret, rtol=1.0e-9, atol=1.0e-9
        )
        m = x.groupby(nav.date.str[:7]).last()
        if r.end == "2026-12-11":
            m = m.iloc[:-1]
        month = np.r_[1.0, m]
        rolling = (month[36:] / month[:-36]) ** (1 / 3) - 1
        assert r.windows == len(rolling) and r.hits == int((rolling >= 0.20).sum())
        if r.bps:
            verify = ledger[ledger.code.eq(r.code) & ledger.bps.eq(r.bps)]
            assert len(verify) == 1 and verify.days.item() == len(x)
            if hasattr(r, "claims"):
                assert verify.receipts.item() == r.claims
            else:
                assert verify.payments.item() == r.payments
        rows.append(
            dict(
                scope=folder.name,
                period=period,
                code=r.code,
                bps=r.bps,
                cagr=cagr,
                error=abs(cagr - r.cagr),
                drawdown=r.drawdown,
                post_trade_dd=draw,
                hits=r.hits,
                windows=r.windows,
            )
        )
    return rows


def validate():
    fees = evidence(HOME)
    assert len(fees) == 134 and fees.evidence.eq("incomplete").sum() == 8
    out = HOME / "out"
    ledger = pd.read_csv(out / "rebuild.csv")
    assert len(ledger) == 108 and ledger.max_relative_error.max() < 1e-8
    old = pd.read_csv(out / "calendar_recheck.csv")
    assert len(old) == 126 and old.max_relative.max() < 1.0e-8
    grid = []
    for k in ["large", "mid", "broad"]:
        coverage = pd.read_csv(out / k / "coverage.csv")
        assert (
            len(coverage) == 360
            and coverage.signal.is_unique
            and coverage.trade.is_monotonic_increasing
        )
        assert (coverage.signal < coverage.trade).all()
        assert coverage.scope.eq({"large": 500, "mid": 1500, "broad": 2000}[k]).all()
        for w in ["linked", "first", "later"]:
            rows = ledger[ledger.universe.eq(k) & ledger.period.eq(w)]
            grid.extend(period_check(out / k, w, MODELS, rows))
    check = pd.read_csv(out / "decision.csv")
    assert (
        len(check) == 180 and not check.duplicated(["universe", "code", "test"]).any()
    )
    assert check.primary.eq(check.universe.eq("broad") & check.code.eq("R10")).all()
    passed = check.groupby(["universe", "code"]).passed.sum()
    assert list(passed[passed.eq(15)].index) == [("large", "P10")]
    return pd.DataFrame(grid)


if __name__ == "__main__":
    rows = validate()
    print("Paths checked", len(rows), "CAGR error", rows.error.max())
