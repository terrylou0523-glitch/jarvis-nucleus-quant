"""Offline checks and export. Uses only the published tables, without vendor observations."""

from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "out"
SAMPLES = {
    "history": ("first", "later", "linked"),
    "sp500": ("linked", "recent"),
    "vanguard": ("linked", "recent"),
}
CODES = ["A100", "B100", "S100", "A90", "B90", "S90"]


def validate():
    rows = []
    for u, parts in SAMPLES.items():
        s = OUT / u
        if u != "history":
            samples = pd.read_csv(s / "coverage.csv")
            assert (samples.screened == samples.quoted + samples.no_quote).all()
            assert (
                samples.quoted
                == samples.low + samples.warmup + samples.gap + samples.eligible
            ).all()
            if u == "vanguard":
                assert (samples.public < samples.signal).all() and (
                    samples.as_of < samples.public
                ).all()
                assert (
                    samples.public.nunique() == 29 and (samples.screened == 500).all()
                )
        for period in parts:
            z = s / (period + "_")

            def read(t, base=z):
                return pd.read_csv(str(base) + t)

            orders = read("orders.csv")
            assert (
                (orders.signal < orders["first"]) & (orders["first"] < orders.second)
            ).all()
            assert orders.positions.eq(12).all()
            assert np.allclose(orders.target_s90, np.where(orders.bull, 0.90, 0.225))
            a = read("annual.csv")
            g = read("grid.csv")
            q = read("equity.csv.gz")
            assert (
                q.date.is_unique
                and q.date.is_monotonic_increasing
                and read("missing.csv").empty
            )
            years = q.date.str[:4].astype(int)
            r = (
                pd.Timestamp(q.date.iat[-1]) - pd.Timestamp(q.date.iat[0])
            ).days / 365.2425
            assert np.allclose(r, g.years)
            for bp in [10, 25]:
                assert set(g[g.bps == bp].code) == set(CODES)
                for weight in ["90", "100"]:
                    key = weight + "_" + str(bp)
                    assert np.allclose(
                        (q["A" + key] + q["B" + key]) / 2, q["S" + key], rtol=1e-10
                    )
            for b in g.itertuples():
                key = b.code + ("_" + str(b.bps) if b.bps else "")
                v = q[key]
                assert (v > 0).all() and b.unknown == 0
                assert abs(v.iat[-1] ** (1 / r) - 1 - b.cagr) < 1e-9
                byyr = v.groupby(years).last()
                ann = byyr / byyr.shift(1, fill_value=1.0) - 1.0
                assert np.allclose(
                    ann.values,
                    a[(a.code == b.code) & (a.bps == b.bps)].ret.values,
                    rtol=1e-8,
                    atol=1e-10,
                )
                draw = 1.0 - v / v.cummax().clip(lower=1.0)
                assert draw.max() <= b.drawdown + 1e-9
                monthly = v.groupby(q.date.str[:7]).last().to_numpy()
                if u != "history":
                    monthly = monthly[:-1]
                roll = (monthly[35:] / np.r_[1.0, monthly][:-36]) ** (1 / 3) - 1
                assert len(roll) == b.windows and (roll >= 0.2).sum() == b.hits
                rows.append(
                    {
                        "universe": u,
                        "period": period,
                        "code": b.code,
                        "bps": b.bps,
                        "return_pass": b.cagr >= 0.20,
                        "annual_ge20": int((ann >= 0.20).sum()),
                        "loss_years": int((ann < 0).sum()),
                        "worst_year": int(ann.idxmin()),
                        "worst_return": ann.min(),
                        "best_year": int(ann.idxmax()),
                        "best_return": ann.max(),
                        "lowest_close": b.drawdown,
                        "close_only": draw.max(),
                    }
                )
    receipts = pd.read_csv(ROOT / "terms.csv")
    assert len(receipts) == 14 and receipts.asset.is_unique
    assert (receipts.last_session <= receipts.evidence_by).all() and (
        receipts.evidence_by < receipts.day
    ).all()
    assert receipts.sha256.str.fullmatch("[0-9a-f]{64}").all()
    log = pd.read_csv(OUT / "replay.csv")
    assert (
        len(log) == 42
        and log.max_error.max() < 2e-9
        and log.drawdown_error.max() < 1e-8
    )
    return pd.DataFrame(rows)


def reconcile():
    v = []
    for u in ("sp500", "vanguard"):
        quotes = pd.read_csv(OUT / u / "coverage.csv")
        summed = (
            quotes[
                [
                    "screened",
                    "quoted",
                    "no_quote",
                    "low",
                    "warmup",
                    "gap",
                    "eligible",
                    "source_proxy",
                ]
            ]
            .sum()
            .to_dict()
        )
        v.append(
            dict(
                universe=u, months=len(quotes), **{k: int(x) for k, x in summed.items()}
            )
        )
    return pd.DataFrame(v)


if __name__ == "__main__":
    a = validate()
    a.to_csv(OUT / "period_check.csv", index=False, float_format="%.12g")
    b = reconcile()
    b.to_csv(OUT / "screen_summary.csv", index=False)
    print("validated", len(a), "paths, screen checks", b.screened.sum())
