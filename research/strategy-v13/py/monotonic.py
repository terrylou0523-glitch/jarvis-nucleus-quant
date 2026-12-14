"""Event-time signal diagnostics subsequent to next close, before any trading costs."""

import numpy as np
import pandas as pd
from events13 import FIRST, OUT, D, panel
from scipy.stats import spearmanr


def cross_section(p):
    key = p.universe
    z = pd.read_csv(D / (key + "_cross.csv.gz"))
    groups = list(z.groupby("h", sort=True))
    results = []
    for (h, x), (k, y) in zip(groups, groups[1:]):
        j = x.slot.to_numpy(int)
        buy = p.tradeable[h, j]
        exact = (
            buy
            & p.tradeable[k, j]
            & np.all(np.isfinite(p.returns[h + 1 : k + 1, j]), axis=0)
            & np.all(p.tradeable[h + 1 : k + 1, j], axis=0)
        )
        ret = np.expm1(
            np.sum(np.log1p(p.returns[h + 1 : k + 1, j[exact]].astype(float)), axis=0)
        )
        test = x[exact].copy()
        assert len(test) >= 200
        test["outcome"] = ret
        ic = spearmanr(test.E, ret).statistic
        icd = spearmanr(test.D, ret).statistic
        icm = spearmanr(test.M, ret).statistic
        levels = (test.E.rank(method="first", pct=True) * 5).apply(np.ceil).astype(int)
        buckets = test.outcome.groupby(levels).mean().to_list()
        # A deliberately conservative spread in case missing end marks cluster by signal.
        all_bought = x[buy].copy()
        b = (all_bought.E.rank(method="first", pct=True) * 5).apply(np.ceil).astype(int)
        all_bought["outcome"] = test.outcome.reindex(all_bought.index)
        tail = (
            all_bought.loc[b == 5, "outcome"].fillna(-1.0).mean()
            - all_bought.loc[b == 1, "outcome"].fillna(1.0).mean()
        )
        results.append(
            dict(
                signal=p.days[h - 1],
                entry=p.days[h],
                end=p.days[k],
                year=int(p.years[h]),
                observed=len(x),
                blocked=len(x) - int(buy.sum()),
                gaps=int(buy.sum() - len(ret)),
                pairs=len(ret),
                rho=ic,
                composite=icd,
                momentum=icm,
                **{f"q{i + 1}": v for i, v in enumerate(buckets)},
                spread=buckets[-1] - buckets[0],
                gap_stress=tail,
            )
        )
    frame = pd.DataFrame(results)
    agg = frame.groupby("year").agg(
        months=("entry", "count"),
        pairs=("pairs", "sum"),
        rho=("rho", "mean"),
        composite=("composite", "mean"),
        momentum=("momentum", "mean"),
        spread=("spread", "mean"),
        stressed=("gap_stress", "mean"),
    )
    frame.to_csv(OUT / key / "diagnostics.csv", index=False, float_format="%.11g")
    agg.to_csv(OUT / key / "by_year.csv", float_format="%.11g")
    print(
        key,
        "months",
        len(frame),
        "pairs",
        frame.pairs.sum(),
        "gaps",
        frame.gaps.sum(),
        "rho and spread",
        frame[
            [
                "rho",
                "composite",
                "momentum",
                "q1",
                "q2",
                "q3",
                "q4",
                "q5",
                "spread",
                "gap_stress",
            ]
        ]
        .mean()
        .round(5)
        .to_dict(),
        "positive years",
        int((agg.spread > 0).sum()),
        "of",
        len(agg),
        flush=True,
    )


if __name__ == "__main__":
    for k in FIRST:
        cross_section(panel(k))
