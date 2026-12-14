"""Post-hoc timing diagnostic. Continued membership is not a new independent event."""

import pandas as pd
from study import groups, stage, FACTORS, HORIZONS, save


def continued(panel):
    rows = []
    for f in FACTORS:
        previous = set()
        for month, frame in panel.groupby("month"):
            q = groups(frame, f)
            now = set(q.ticker[q.high]) if q is not None else set()
            held = now & previous
            if held:
                for horizon in HORIZONS:
                    s = frame.loc[
                        frame.ticker.isin(held), "event" + str(horizon)
                    ].dropna()
                    if len(s):
                        rows.append(
                            dict(
                                factor=f,
                                month=month,
                                horizon=horizon,
                                n=len(s),
                                excess=s.mean(),
                            )
                        )
            previous = now
    data = pd.DataFrame(rows)
    res = []
    for seg in ("early", "repeat", "holdout", "full"):
        x = data if seg == "full" else data[data.month.map(stage) == seg]
        for (f, h), g in x.groupby(["factor", "horizon"]):
            res.append(
                dict(
                    factor=f,
                    segment=seg,
                    horizon=h,
                    n=g.n.sum(),
                    months=len(g),
                    excess=g.excess.mean(),
                    win=(g.excess > 0).mean(),
                )
            )
    return pd.DataFrame(res)


if __name__ == "__main__":
    z = continued(pd.read_csv("final.csv.gz", low_memory=False))
    save({"continued": z}, "results")
    print(z[z.segment == "holdout"])
