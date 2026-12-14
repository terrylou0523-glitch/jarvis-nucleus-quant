"""Supplementary attribution and input checks. Never used in model selection."""

import pandas as pd
import numpy as np
from study import groups, stage, FACTORS, save, control, net, inference


def earnings(p):
    aux = pd.read_csv(
        "extra/quarters.csv",
        usecols=["ticker", "accel", "filed", "end"],
        parse_dates=["filed", "end"],
    )
    ind = pd.read_csv(
        "extra/mapping.csv", parse_dates=["member_from", "member_until", "confirmed"]
    )
    assert not (set(p.ticker[p.accel.notna()]) & set(aux.ticker))
    base = p.loc[p.ticker.isin(aux.ticker), ["ticker", "signal"]].reset_index()
    base.signal = pd.to_datetime(base.signal)
    z = pd.merge_asof(
        base.sort_values("signal"),
        aux.sort_values(["filed", "end"]),
        by="ticker",
        left_on="signal",
        right_on="filed",
        allow_exact_matches=False,
    )
    z = z.merge(ind, on="ticker", validate="m:1").set_index("index")
    ok = (
        (z.signal >= z.member_from)
        & (z.signal < z.member_until)
        & (z.signal > z.confirmed)
        & (z.signal - z.filed).dt.days.between(1, 125)
        & (z.signal - z.end).dt.days.between(1, 180)
    )
    expanded = p.accel.copy()
    expanded.loc[z.index] = z.accel.where(ok)
    main = pd.read_csv("accel/quarters.csv")
    # All four underlying income figures must be standalone filings.
    method = main.set_index(["ticker", "end"]).method.to_dict()
    prior = main.set_index(["ticker", "end"]).prior_end.to_dict()
    direct = {
        (r.ticker, r.end)
        for r in main[main.accel.notna()].itertuples()
        if all(
            method.get((r.ticker, end)) == "DIRECT"
            for end in [
                r.end,
                r.prev_end,
                r.prior_end,
                prior.get((r.ticker, r.prev_end)),
            ]
        )
    }
    standalone = p.accel.where(
        pd.Series([(r.ticker, r.end) in direct for r in p.itertuples()], index=p.index)
    )
    return expanded, standalone


def main():
    panel = pd.read_csv("final.csv.gz", low_memory=False)
    panel = panel[panel.month >= "2015-01"].reset_index(drop=True)
    panel["expanded"], panel["direct"] = earnings(panel)
    scenarios = {
        "primary": panel,
        "common_3": panel.dropna(subset=["flow", "sector", "accel"]),
        "common_4": panel.dropna(subset=FACTORS),
        "expanded": panel.assign(accel=panel.expanded),
        "direct": panel.assign(accel=panel.direct),
        "backfilled": panel.assign(revision=panel.revision_backfill),
    }
    data = []
    for scenario, p in scenarios.items():
        for month, x in p.groupby("month"):
            for f in FACTORS:
                if scenario in ("expanded", "direct") and f != "accel":
                    continue
                if scenario == "backfilled" and f != "revision":
                    continue
                if scenario == "common_3" and f == "revision":
                    continue
                q = groups(x, f)
                if q is None:
                    continue
                h = q[q.high]
                l = q[q.low]
                data.append(
                    dict(
                        scenario=scenario,
                        month=month,
                        factor=f,
                        n=len(q),
                        breadth=h[f].mean(),
                        high_base=h.ret.mean() - q.ret.mean(),
                        low_base=l.ret.mean() - q.ret.mean(),
                        spread=h.ret.mean() - l.ret.mean(),
                        controlled=control(q, f),
                        rank_ic=q[f].rank().corr(q.ret.rank()),
                        top_net=net(h, 0.001),
                        spy=q.spy.iloc[0],
                        top_spy=net(h, 0.001) - q.spy.iloc[0],
                    )
                )
    m = pd.DataFrame(data)
    out = []
    loo = []
    for (scenario, f), v in m.groupby(["scenario", "factor"]):
        for segment in ["early", "repeat", "holdout", "full"]:
            q = v if segment == "full" else v[v.month.map(stage) == segment]
            if q.empty:
                continue
            lo, hi, _ = inference(q.spread)
            out.append(
                dict(
                    scenario=scenario,
                    factor=f,
                    segment=segment,
                    months=len(q),
                    rows=q.n.sum(),
                    spread=q.spread.mean(),
                    lo=lo,
                    hi=hi,
                    controlled=q.controlled.mean(),
                    rank_ic=q.rank_ic.mean(),
                    high_base=q.high_base.mean(),
                    low_base=q.low_base.mean(),
                    top_spy=q.top_spy.mean(),
                )
            )
        if scenario == "primary":
            for y in sorted(set(v.month.str[:4])):
                rest = v[v.month.str[:4] != y]
                loo.append(
                    dict(
                        factor=f,
                        omitted=y,
                        months=len(rest),
                        spread=rest.spread.mean(),
                        controlled=rest.controlled.mean(),
                    )
                )
    res = pd.DataFrame(out)
    save({"robustness": res, "omit_year": pd.DataFrame(loo)}, "results")
    print(res[res.segment.isin(["holdout", "full"])].to_string(index=False))


if __name__ == "__main__":
    main()
