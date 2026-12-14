"""Coverage stress. Omit each affected month without using its return.
This replays input gating only. Current exchange membership is unavailable historically.
"""

from types import SimpleNamespace

import numpy as np
import pandas as pd
from bridge15 import panel
from evaluate11 import reference
from orders14 import Model
from rebuild13 import reconstruct
from replica15 import OUT
from sleeves import performance
from transfer15 import evidence, trade

DEST = OUT / "filings"


def analyze():
    p = panel()
    notes = pd.read_csv(DEST / "paper_screen.csv")
    assert len(p.signals) == len(notes) == 60 and notes.matched.all()
    drop = set(notes.loc[~notes.inputs_valid, "day"])
    p.signals = {h: s for h, s in p.signals.items() if s["signal"] not in drop}
    records = []
    for key, a, b in [
        ("linked", 2022, 2026),
        ("recent", 2025, 2026),
        ("overlap", 2022, 2024),
    ]:
        reg = evidence("filings")
        docs = pd.read_csv(DEST / "coverage_settlement.csv")
        for r in docs.itertuples():
            px = p.raw[p.days.index(r.last_session), p.bylabel[r.asset]]
            assert (
                r.evidence_by < r.release and r.last_session < r.evidence_by and px > 0
            )
            reg[r.asset, r.last_session] = SimpleNamespace(
                evidence="filings",
                evidence_by=r.evidence_by,
                ratio=0.0,
                gross_recovery=r.cash_usd / px,
            )

        bench = reference(p, "VTI", a, b)
        for cost in [10, 25, 50]:
            x, s = trade(p, a, b, cost, reg, detail=True)
            info = performance(p, x)
            nav, _, paid, fee = reconstruct(p, a, b, cost, Model("P", 10), reg)
            assert np.max(np.abs(nav / x.nav - 1)) < 1e-8 and paid == len(s.receipts)
            records.append(
                dict(
                    period=key,
                    bps=cost,
                    **info,
                    claims=paid,
                    missing=len(s.blocked),
                    trades=len(s.orders),
                    benchmark=performance(p, bench)["cagr"],
                )
            )
            assert not s.blocked and all(r["verified"] for r in s.receipts)
            if cost == 25:
                days = p.days[x.lo : x.hi]
                ref = pd.read_csv(DEST / (key + "_equity.csv.gz"))
                assert days == ref.date.tolist()
                print(
                    "coverage stress",
                    key,
                    round(info["cagr"] * 100, 3),
                    round(info["drawdown"] * 100, 3),
                    len(s.orders),
                )
                pd.DataFrame(
                    dict(
                        date=days,
                        all_months=ref.P10_25,
                        strict=nav,
                        benchmark=bench.nav,
                    )
                ).to_csv(
                    DEST / (key + "_coverage_stress.csv.gz"),
                    index=False,
                    compression={"method": "gzip", "mtime": 0},
                    float_format="%.12g",
                )
    pd.DataFrame(records).to_csv(
        DEST / "coverage_stress.csv", index=False, float_format="%.12g"
    )


if __name__ == "__main__":
    analyze()
