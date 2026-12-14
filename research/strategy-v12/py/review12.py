"""Independent file-level consistency checks. Calculations here use public outputs only."""

from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "out"
SCOPES = ("vintage", "strict", "edge")
SPLITS = ("linked", "first", "later")


def reports():
    v = pd.read_csv(OUT / "reports.csv")
    x = pd.read_csv(OUT / "mapping.csv.gz")
    assert len(x) == 30000 and len(v) == 60
    assert (
        v["asof"].to_list()
        == pd.date_range("2004-09-30", "2019-06-30", freq="QE")
        .strftime("%Y-%m-%d")
        .to_list()
    )
    assert (v["asof"] < v.public).all() and v.difference.eq(0).all()
    assert not x.duplicated(["asof", "security"]).any()
    assert (
        x.groupby("asof")["rank"]
        .apply(lambda s: sorted(s) == list(range(1, 501)))
        .all()
    )
    assert x.security.str.fullmatch("[0-9a-f]{12}").all()
    assert (x.groupby("asof").inside.sum().to_numpy() == v.within).all()
    assert x.gap_category.eq("absent").sum() == 1 and x.inside.sum() == 29636
    assert v.sha256.str.fullmatch("[0-9a-f]{64}").all() and v.doc.is_unique
    terms = pd.read_csv(ROOT / "additional.csv")
    sources = pd.read_csv(ROOT / "evidence.csv")
    dates = sources.set_index("key").public.to_dict()
    assert terms.asset.is_unique and len(terms) == 6 and sources.key.is_unique
    for r in terms.itertuples():
        assert (
            r.evidence == "filings"
            and r.gross_recovery > 0
            and max(dates[k] for k in r.source.split()) == r.evidence_by < r.release
        )
        if r.ratio:
            assert r.last_session < r.quote_by < r.release
    return v


def validate():
    v = reports()
    all_rows = []
    for test in SCOPES:
        base = OUT / test
        d = pd.read_csv(base / "reports_used.csv")
        assert d.screened.eq(500).all() and len(d) == 180
        assert (d.screened == d.quoted + d.unquoted + d.excluded_for_test).all()
        assert (
            (d.public < d.signal).all()
            and (d.signal < d.trade).all()
            and (d.quoted >= d.eligible).all()
        )
        for r in d.itertuples():
            best = v[v.public < r.signal].iloc[-1]
            assert best["asof"] == r.asof and best.public == r.public
            n = 0
            if test == "strict":
                n = 500 - best.within
            if test == "edge":
                n = int(best.grouped // best.edge)
            assert r.excluded_for_test == n
        assert pd.read_csv(base / "claims.csv").verified.all()
    for test in (*SCOPES, "chain"):
        base = OUT / test
        for period in ["linked"] if test == "chain" else SPLITS:
            folder = base / "history"
            a = pd.read_csv(folder / (period + "_annual.csv"))
            g = pd.read_csv(folder / (period + "_grid.csv"))
            x = pd.read_csv(folder / (period + "_equity.csv.gz"))
            rec = pd.read_csv(folder / (period + "_recovery.csv"))
            assert (
                x.date.is_unique
                and x.date.is_monotonic_increasing
                and len(g) == 26
                and len(rec) == 48
            )
            assert (g.unknown.fillna(0) == 0).all()
            assert set(g.code[g.bps == 0]) == {"SPY", "VTI"}
            for row in g.itertuples():
                name = row.code if row.bps == 0 else row.code + "_" + str(row.bps)
                wealth = x[name]
                assert (
                    x.date.iat[0] == row.start
                    and x.date.iat[-1] == row.end
                    and (wealth > 0).all()
                )
                yr = (pd.Timestamp(row.end) - pd.Timestamp(row.start)).days / 365.2425
                cagr = wealth.iloc[-1] ** (1.0 / yr) - 1.0
                assert abs(cagr - row.cagr) < 1e-10
                group = wealth.groupby(x.date.str[:4]).last()
                expected = a[(a.code == row.code) & a.bps.eq(row.bps)].ret
                assert np.allclose(
                    group / group.shift(1, fill_value=1.0) - 1,
                    expected,
                    rtol=0,
                    atol=1.0e-10,
                )
                trail = wealth.groupby(x.date.str[:7]).last().to_numpy()
                if test == "chain":
                    trail = trail[:-1]
                windows = (trail[35:] / np.r_[1.0, trail][:-36]) ** (1 / 3) - 1
                assert (
                    len(windows) == row.windows
                    and int((windows >= 0.2).sum()) == row.hits
                )
                scaled = np.r_[1.0, wealth]
                assert (
                    np.max(1.0 - scaled / np.maximum.accumulate(scaled))
                    <= row.drawdown + 1.0e-10
                )
                if row.bps:
                    repl = rec[(rec.code == row.code) & rec.bps.eq(row.bps)]
                    assert len(repl) == 2 and np.allclose(
                        repl.cagr, cagr, atol=1.0e-10, rtol=0
                    )
                all_rows.append(
                    dict(
                        scope=test,
                        period=period,
                        code=row.code,
                        bps=row.bps,
                        cagr=cagr,
                        drawdown=row.drawdown,
                        hits=row.hits,
                        windows=row.windows,
                        wins=row.wins,
                        omission=row.omit_best,
                        error=abs(cagr - row.cagr),
                    )
                )
    rebuilt = pd.read_csv(OUT / "rebuild.csv")
    assert len(rebuilt) == 216 and rebuilt.relative_error.max() < 1.0e-8
    bridge = pd.read_csv(OUT / "chain/bridge.csv")
    assert (
        len(bridge) == 22
        and bridge.security.is_unique
        and bridge.greatest_return_difference.max() < 0.003
    )
    separate = pd.read_csv(OUT / "chain/rebuild.csv")
    assert len(separate) == 24 and separate.relative_error.max() < 1.0e-8
    return pd.DataFrame(all_rows)


def decide(z):
    r = z[(z.scope == "vintage") & z.code.eq("C06-50")]
    base = z[(z.scope == "vintage") & z.code.eq("VTI")].set_index("period")
    tests = []
    for x in r.itertuples():

        def record(name, result, x=x):
            tests.append(
                dict(
                    period=x.period,
                    code=x.code,
                    bps=x.bps,
                    test=name,
                    passed=bool(result),
                )
            )

        index = base.loc[x.period]
        record("beats_vti", x.cagr > index.cagr)
        if x.period == "linked":
            record("target", x.cagr >= 0.2)
            record("majority", x.wins > 7)
            record("omit_best", str(x.omission) == "True")
            if x.bps == 25:
                record("risk", x.drawdown <= min(0.40, index.drawdown + 0.05))
    return pd.DataFrame(tests)


if __name__ == "__main__":
    checks = validate()
    decision = decide(checks)
    checks.to_csv(OUT / "summary.csv", index=False, float_format="%.12g")
    decision.to_csv(OUT / "decision.csv", index=False)
    print(
        len(checks),
        "paths verified. Largest CAGR error",
        checks.error.max(),
        "Passed all:",
        decision.passed.all(),
    )
