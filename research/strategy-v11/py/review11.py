"""Offline checks using only public aggregate records. No vendor tape or network required."""

from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
GROUPS = {
    "sp500": ("linked", "first", "later", "recent"),
    "vanguard": ("linked", "recent"),
    "nasdaq": ("linked", "recent"),
    "history": ("linked", "first", "later"),
}
REF = {"history": "US", "sp500": "SPY", "nasdaq": "QQQ", "vanguard": "VTI"}


def validate():
    records = pd.read_csv(ROOT / "additional.csv")
    evidence = pd.read_csv(ROOT / "evidence.csv")
    docs = evidence.set_index("document").filed.to_dict()
    assert (
        records[["universe", "asset", "last_session"]].drop_duplicates().shape[0]
        == len(records)
        == 22
    )
    assert (
        records.evidence.eq("filings").sum() == 21
        and evidence.document.is_unique
        and evidence.sha256.str.fullmatch("[0-9a-f]{64}").all()
    )
    for row in records.itertuples():
        assert max(docs[s] for s in row.source.split()) == row.evidence_by < row.release
        assert (row.evidence == "filings") == bool(np.isfinite(row.gross_recovery))
        if row.ratio:
            assert row.last_session < row.quote_by < row.release
    results = []
    collection = ROOT / "out"
    for u, periods in GROUPS.items():
        d = collection / u
        c = pd.read_csv(d / "coverage.csv")
        assert (
            (c.signal < c.trade).all()
            and c.signal.is_unique
            and (c.scope >= c.eligible).all()
            and (c.eligible >= c.trend).all()
        )
        for segment in periods:

            def frame(name, ext=".csv", d=d, segment=segment):
                return pd.read_csv(d / (segment + "_" + name + ext))

            grid = frame("grid")
            nav = frame("equity", ".csv.gz")
            ann = frame("annual")
            checks = frame("checks")
            stops = frame("exits")
            orders = frame("orders")
            assert (
                nav.date.is_unique
                and nav.date.is_monotonic_increasing
                and (orders.signal < orders.trade).all()
                and orders.groupby("code").trade.nunique().eq(len(orders) // 12).all()
            )
            assert (
                set(orders.code) == set(grid[grid.bps == 25].code)
                and grid.bps.eq(10).sum() == grid.bps.eq(25).sum() == 12
            )
            assert set(stops.trade).isdisjoint(set(orders.trade))
            assert len(nav.columns) == len(grid) + 1
            years = (
                pd.Timestamp(nav.date.iat[-1]) - pd.Timestamp(nav.date.iat[0])
            ).days / 365.2425
            for row in grid.itertuples():
                name = row.code if row.bps == 0 else row.code + "_" + str(row.bps)
                curve = nav[name]
                assert (
                    (curve > 0).all()
                    and len(curve) == row.days
                    and row.start == nav.date.iat[0]
                    and row.end == nav.date.iat[-1]
                )
                grow = curve.iloc[-1] ** (1 / years) - 1.0
                annual = ann[(ann.code == row.code) & (ann.bps == row.bps)]
                a = curve.groupby(nav.date.str[:4]).last()
                assert np.allclose(
                    a / a.shift(1, fill_value=1.0) - 1, annual.ret, atol=2e-10, rtol=0.0
                )
                assert (
                    abs(grow - row.cagr) < 1e-10
                    and abs(curve.iloc[-1] - 1 - row.total) < 1.0e-8
                )
                seq = np.r_[1.0, curve.to_numpy()]
                assert (
                    np.max(1.0 - seq / np.maximum.accumulate(seq))
                    <= row.drawdown + 1e-10
                )
                monthly = curve.groupby(nav.date.str[:7]).last().to_numpy()
                if row.end == "2026-12-11":
                    monthly = monthly[:-1]
                z = (monthly[35:] / np.r_[1.0, monthly][:-36]) ** (1 / 3) - 1
                assert len(z) == row.windows and (z >= 0.2).sum() == row.hits
                if row.bps == 25:
                    events = stops[stops.code == row.code]
                    assert len(events) == row.exits
                    if len(events):
                        assert (
                            events[events.measurable].trade
                            < events[events.measurable].next_trade
                        ).all()
                if row.code in ("M06-50", "C06-50"):
                    key = checks[
                        (checks.bps == row.bps) & (checks.code == row.code)
                    ].iloc[0]
                    assert np.isclose(row.cagr - key.baseline, key.cagr_diff)
                    assert row.unknown == 0 and key.one_day_later_unknown == 0
                    assert np.isclose(row.drawdown - key.baseline_dd, key.dd_diff)
                results.append(
                    dict(
                        universe=u,
                        segment=segment,
                        code=row.code,
                        bps=row.bps,
                        cagr=grow,
                        max_drawdown=row.drawdown,
                        terminal=curve.iloc[-1],
                        cagr_error=abs(grow - row.cagr),
                    )
                )
        if u == "history":
            rec = frame("recovery")
            assert len(rec) == 48 and set(rec.recovery) == {0.0, 1.0}
    for item in [pd.read_csv(collection / "decision.csv")]:
        assert not item.groupby("code").passed.all().any()
    rebuilt = pd.read_csv(collection / "rebuild.csv")
    assert len(rebuilt) == 264 and rebuilt.max_relative_error.max() < 1e-8
    return pd.DataFrame(results)


if __name__ == "__main__":
    z = validate()
    z.to_csv(ROOT / "out/summary.csv", index=False, float_format="%.12g")
    print(
        len(z),
        "paths with recomputed annual, rolling and linked returns, max CAGR abs error",
        z.cagr_error.max(),
    )
