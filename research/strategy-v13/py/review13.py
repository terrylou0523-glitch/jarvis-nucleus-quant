"""Read published outputs alone without vendor data, the engine or model imports."""

from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "out"
PERIODS = {
    "vintage": ("linked", "early", "late"),
    "vanguard": ("linked", "recent"),
    "sp500": ("linked", "late", "recent"),
}
MODELS = {f"{m}{n:02d}{t}" for m in "DEM" for n in (8, 16) for t in "WM"}


def filings():
    extra = pd.read_csv(ROOT / "additional.csv")
    ref = pd.read_csv(ROOT / "evidence.csv")
    assert (
        ref.key.is_unique
        and ref.url.str.startswith("https://www.sec.gov/Archives/edgar/data/").all()
    )
    assert (
        ref.sha256.str.fullmatch("[0-9a-f]{64}").all()
        and not extra.duplicated(["asset", "last_session"]).any()
    )
    m = ref.set_index("key").public
    for r in extra.itertuples():
        assert max(m[t] for t in r.source.split()) == r.evidence_by < r.release
        assert r.evidence == "filings" and r.gross_recovery > 0
        if r.ratio:
            assert r.last_session < r.quote_by < r.release


def validate():
    filings()
    ledger = pd.read_csv(OUT / "rebuild.csv")
    assert ledger.max_relative_error.max() < 1.0e-8 and len(ledger) == 192
    assert not ledger.duplicated(["universe", "period", "code", "bps"]).any()
    result = []
    for name, periods in PERIODS.items():
        base = OUT / name
        z = pd.read_csv(base / "coverage.csv")
        assert (
            (z.signal < z.trade).all()
            and z.trade.is_unique
            and z.trade.is_monotonic_increasing
        )
        assert (
            (z.weekly | z.monthly).all()
            and (z.universe >= z.quoted).all()
            and (z.eligible >= z.measured).all()
        )
        assert (z.passing <= z.positive).all() and (z.measured <= z.has_event).all()
        if name != "sp500":
            assert z.universe.eq(500).all() and (z.public < z.signal).all()
        actions = pd.read_csv(base / "claims.csv")
        assert actions.verified.all() and (actions.last_session < actions.day).all()
        diag = pd.read_csv(base / "diagnostics.csv")
        assert (diag.entry < diag.end).all() and (diag.signal < diag.entry).all()
        assert (diag.observed == diag.pairs + diag.gaps + diag.blocked).all()
        assert np.allclose(diag.q5 - diag.q1, diag.spread)
        for period in periods:
            f = base / (period + "_")

            def get(s, f=f):
                return pd.read_csv(str(f) + s)

            grid = get("grid.csv")
            years = get("annual.csv")
            nav = get("equity.csv.gz")
            orders = get("orders.csv")
            assert (orders.signal < orders.trade).all() and orders.bps.eq(25).all()
            assert not orders.duplicated(["code", "trade"]).any()
            timing = z.set_index("trade")
            for suffix, freq in [("M", "monthly"), ("W", "weekly")]:
                trades = orders[orders.code.str.endswith(suffix)].trade
                assert timing.loc[trades, freq].all()
            assert grid.unknown.fillna(0).eq(0).all()
            for fee in (10, 25):
                assert set(grid[grid.bps == fee].code) == MODELS
            assert (
                nav.date.is_monotonic_increasing
                and nav.date.is_unique
                and len(nav.columns) == len(grid) + 1
            )
            assert get("resampling.csv").repetitions.eq(50000).all()
            for r in grid.itertuples():
                key = r.code if not r.bps else r.code + "_" + str(r.bps)
                x = nav[key]
                assert (
                    x.gt(0).all()
                    and nav.date.iloc[0] == r.start
                    and nav.date.iloc[-1] == r.end
                )
                yr = (pd.Timestamp(r.end) - pd.Timestamp(r.start)).days / 365.2425
                c = x.iloc[-1] ** (1.0 / yr) - 1
                assert abs(c - r.cagr) < 1.0e-9
                v = x.groupby(nav.date.str[:4]).last()
                a = years[(years.code == r.code) & years.bps.eq(r.bps)]
                assert v.index.astype(int).tolist() == a.year.tolist()
                assert np.allclose(
                    v / v.shift(1, fill_value=1.0) - 1.0,
                    a.ret,
                    atol=1.0e-9,
                    rtol=1.0e-9,
                )
                m = x.groupby(nav.date.str[:7]).last()
                if nav.date.iloc[-1] == "2026-12-11":
                    m = m.iloc[:-1]
                rolling = (
                    m.to_numpy()[35:] / np.r_[1.0, m.to_numpy()][: max(len(m) - 35, 0)]
                ) ** (1 / 3) - 1
                assert (
                    r.windows == len(rolling) and int((rolling >= 0.2).sum()) == r.hits
                )
                draw = (1.0 - x / x.cummax().clip(lower=1.0)).max()
                # The strategy ledger also observes the close just before each fee.
                assert -1.0e-9 < r.drawdown - draw <= 2 * r.bps / 1.0e4 + 1.0e-9
                if r.bps:
                    q = ledger[
                        (ledger.universe == name)
                        & ledger.period.eq(period)
                        & ledger.code.eq(r.code)
                        & ledger.bps.eq(r.bps)
                    ]
                    assert (
                        len(q) == 1
                        and q.payments.item() == r.payments
                        and q.days.item() == r.days
                    )
                result.append(
                    dict(
                        universe=name,
                        period=period,
                        code=r.code,
                        bps=r.bps,
                        cagr=c,
                        error=abs(c - r.cagr),
                        post_trade_dd=draw,
                        drawdown=r.drawdown,
                        windows=r.windows,
                        hits=r.hits,
                    )
                )
    verdict = pd.read_csv(OUT / "decision.csv")
    assert (
        not verdict.duplicated(["code", "test"]).any()
        and (verdict.primary == (verdict.code == "D08W")).all()
    )
    assert verdict.groupby("code").size().eq(24).all()
    return pd.DataFrame(result)


if __name__ == "__main__":
    r = validate()
    print(len(r), "checked including benchmarks. Max annualized error", r.error.max())
