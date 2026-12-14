"""Verify the published P10 results offline. No market feeds or engine state needed."""

import json
import sys
from pathlib import Path

import pandas as pd

HOME = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HOME.parent / "strategy-v14" / "py"))
from review14 import evidence, period_check

FAMILIES = {
    **{k: ["linked", "first", "later"] for k in ("large", "narrow", "wider", "lag")},
    "vintage": ["linked"],
    "vanguard": ["linked", "recent"],
    "nasdaq": ["linked", "recent"],
    "sp500": ["linked", "early", "late", "recent"],
    "filings": ["linked", "overlap", "recent"],
}


def source_check(home=HOME):
    assert len(evidence(home)) == 6
    ref = json.loads((home / "sources/reference.json").read_text())
    assert (
        ref["extraction"]["records"] == 603018 and ref["extraction"]["issuers"] == 11205
    )
    assert len(ref["segmented"]) == 21 and len(ref["quotes"]) == 107
    covers = pd.read_csv(home / "sources/covers.csv")
    assert len(covers) == 815 and covers.accession.is_unique
    assert covers.url.str.startswith("https://www.sec.gov/Archives/edgar/data/").all()
    assert covers.sha256.str.fullmatch("[0-9a-f]{64}").all()
    assert covers.filed.max() < "2026-12-11"
    out = home / "out"
    rep = pd.read_csv(out / "replication.csv")
    assert len(rep) == 360 and rep.signal.is_unique and (rep.signal < rep.trade).all()
    assert rep[["same_dates", "same_guard", "same_rank"]].all().all()
    sizes = pd.read_csv(out / "size_coverage.csv")
    assert len(sizes) == 1440 and not sizes.duplicated(["key", "signal"]).any()
    for key, n in [("large", 500), ("lag", 500), ("narrow", 450), ("wider", 550)]:
        block = sizes[sizes.key.eq(key)]
        assert block.signal.tolist() == rep.signal.tolist() and block.names.eq(n).all()
    cov = pd.read_csv(out / "filings/coverage.csv")
    assert (
        len(cov) == 60 and cov.signal.is_unique and cov.signal.is_monotonic_increasing
    )
    for k in ("asof", "public", "latest_filing", "oldest_end"):
        assert (cov[k] < cov.signal).all()
    ages = (pd.to_datetime(cov.signal) - pd.to_datetime(cov.oldest_end)).dt.days
    assert ages.between(1, 185).all() and (cov.signal < cov.trade).all()
    assert cov.largest.eq(500).all() and cov.quoted.eq(500).all()
    assert (cov.scope >= cov.identified).all() and (cov.cap >= cov.largest).all()
    assert (cov.reported >= cov.cap).all() and (cov.nominal >= cov.cap).all()
    assert cov.digest.str.fullmatch("[0-9a-f]{64}").all()
    overlap = pd.read_csv(out / "filings/overlap.csv")
    assert (
        overlap.day.tolist() == cov.signal.iloc[:36].tolist()
        and overlap.same_state.all()
    )
    assert overlap.top10_shared.between(0, 10).all()
    claims = pd.concat(
        [pd.read_csv(f) for f in sorted(out.glob("*/claims.csv"))], ignore_index=True
    )
    assert claims.verified.all() and (claims.gross > 0).all()
    pd.testing.assert_frame_equal(pd.read_csv(out / "claims.csv"), claims)
    return rep, cov, overlap


def validate(home=HOME):
    rep, cov, overlap = source_check(home)
    rows = []
    for key, periods in FAMILIES.items():
        folder = home / "out" / key
        assert {f.stem.removesuffix("_grid") for f in folder.glob("*_grid.csv")} == set(
            periods
        )
        for period in periods:
            ledger = pd.read_csv(folder / (period + "_rebuild.csv"))
            assert len(ledger) == 3 and ledger.max_relative_error.max() < 1e-8
            assert ledger.scope.eq(key).all() and ledger.period.eq(period).all()
            grid = pd.read_csv(folder / (period + "_grid.csv"))
            assert grid.unknown.eq(0).all()
            if (folder / (period + "_payments.csv")).exists():
                cash = pd.read_csv(folder / (period + "_payments.csv"))
                assert cash.verified.all() and (cash.day > cash.last_session).all()
                assert len(cash) == grid[grid.bps.eq(25)].claims.item()
            orders = pd.read_csv(folder / (period + "_orders.csv"))
            assert (
                orders.exposure.between(0, 1.0000001).all()
                and orders.names.le(10).all()
            )
            assert orders.loc[~orders.bull, "exposure"].eq(0.25).all()
            rows.extend(period_check(folder, period, {"P10"}, ledger))
    result = pd.DataFrame(rows)
    assert len(result[result.bps.gt(0)]) == 72
    print(
        f"{len(rep)} dates and ranks, {len(cov)} filing months, {len(overlap)} common months, "
        f"{len(result)} daily paths, max CAGR difference {result.error.max():.3g}"
    )
    return result


if __name__ == "__main__":
    validate()
