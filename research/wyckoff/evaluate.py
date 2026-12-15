"""Calendar-clustered paired returns and prespecified stress tests."""

from argparse import ArgumentParser
from pathlib import Path

import numpy as np
import pandas as pd

CODES = (
    "SC",
    "AR",
    "ST",
    "SPRING",
    "TEST",
    "HL",
    "EXPIRED",
    "SOS",
    "LPS",
    "MARKUP",
    "LOST",
    "FALSE",
)
PERIODS = {
    "all": (2012, 2025),
    "2012–18": (2012, 2018),
    "2019–21": (2019, 2021),
    "2022–25": (2022, 2025),
}
PRIMARY = "SOS"
SEED = 221215


def net(r, bp=10):
    fee = bp / 10000
    return (1 + r) * (1 - fee) / (1 + fee) - 1


def clusters(z, months=3):
    """Bootstrap full observed clusters, retaining within-period daily dependence."""
    if z.empty:
        return 0, np.nan, np.nan
    dates = pd.to_datetime(z.index)
    group = dates.year * 12 + dates.month - 1
    totals = z.groupby(group // months).agg(["sum", "count"]).to_numpy()
    n = len(totals)
    if n < 2:
        return n, np.nan, np.nan
    draws = np.random.default_rng(SEED).integers(n, size=(5000, n))
    sample = totals[draws].sum(axis=1)
    lower, upper = np.quantile(sample[:, 0] / sample[:, 1], [0.025, 0.975])
    return n, lower, upper


def summary(events, h=20, fee=10):
    x = events[events[f"ripe{h}"]].copy()
    raw, peer = x[f"raw{h}"], x[f"peer{h}"]
    y = pd.DataFrame(
        {
            "event": net(raw, fee),
            "control": net(peer, fee),
            "spy": net(x[f"spy{h}"], fee),
            "date": x.date,
        }
    ).dropna(subset=["event", "control"])
    y["pair"] = y.event - y.control
    both = y.groupby("date")[["event", "control", "pair", "spy"]].mean()
    daily = both.pair
    k, lo, hi = clusters(daily)
    _j, lo2, hi2 = clusters(daily, 6)
    r = net(raw.dropna(), fee)
    result = {
        "signals": len(events),
        "ripe": len(x),
        "returns": len(r),
        "paired": len(y),
        "days": len(daily),
        "quarters": k,
        "raw_net": r.mean(),
        "win": (r > 0).mean(),
        "median": r.median(),
        "p05": r.quantile(0.05),
        "event_day": both.event.mean(),
        "peer_day": both.control.mean(),
        "spy_day": both.spy.mean(),
        "pair": daily.mean(),
        "ci_lo": lo,
        "ci_hi": hi,
        "half_lo": lo2,
        "half_hi": hi2,
        "day_win": (daily > 0).mean(),
        "unclustered": y.pair.mean(),
    }
    if h == 20:
        control = x[["p0", "p1", "p2", "p3", "p4"]]
        # Illustrative adverse and symmetric assumptions for missing outcomes.
        worst = net(raw.fillna(-0.5), fee) - net(control.fillna(0.5).mean(axis=1), fee)
        same = net(raw.fillna(-0.5), fee) - net(control.fillna(-0.5).mean(axis=1), fee)
        result.update(
            held=x.held.mean(),
            mae=x.mae.mean(),
            mae05=x.mae.quantile(0.05),
            later_removed=x.ever_removed.sum(),
            mean_distance=x.distance.mean(),
            stressed=worst.groupby(x.date).mean().mean(),
            symmetric=same.groupby(x.date).mean().mean(),
        )
    return result


def write(rows, out, name):
    f = pd.DataFrame(rows)
    f.to_csv(out / (name + ".csv"), index=False, float_format="%.10g")
    return f


def period(e, p):
    a, b = PERIODS[p]
    return e[e.date.str[:4].astype(int).between(a, b)]


def evaluate(src, out):
    out.mkdir(parents=True, exist_ok=True)
    events = {
        s: pd.read_csv(
            src / (s + "_events.csv.gz"),
            dtype={"symbol": str},
            keep_default_na=False,
            na_values=[""],
        )
        for s in ("main", "replication")
    }
    rows, checks, coverage, yearly = [], [], [], []
    for source, ev in events.items():
        assert not ev.duplicated(["date", "symbol"]).any()
        assert not ev.duplicated(["event", "start", "symbol"]).any()
        q = ev[ev.event == PRIMARY]
        for event in CODES:
            e = ev[ev.event == event]
            for h in (5, 20, 60):
                rows.append(
                    dict(source=source, event=event, horizon=h, **summary(e, h))
                )
        for p in PERIODS:
            for fee in (10, 25):
                checks.append(
                    dict(
                        source=source,
                        period=p,
                        fee=fee,
                        **summary(period(q, p), 20, fee),
                    )
                )
        for year, e in q.groupby(q.date.str[:4]):
            yearly.append(dict(year=year, source=source, **summary(e)))
        c = pd.read_csv(src / (source + "_coverage.csv"))
        for p in PERIODS:
            cp = period(c, p)
            coverage.append(
                {
                    "period": p,
                    "source": source,
                    "sessions": len(cp),
                    "first": cp.date.min(),
                    "last": cp.date.max(),
                    "members": cp.members.sum(),
                    "available": cp.daily.sum(),
                    "eligible": cp.eligible.sum(),
                    "rate": cp.eligible.sum() / cp.members.sum(),
                    "median_daily": cp.eligible.median(),
                    "min_daily": cp.eligible.min(),
                    "max_daily": cp.eligible.max(),
                }
            )
        q.to_csv(out / (source + "_sos.csv"), index=False, float_format="%.10g")
    write(rows, out, "events")
    result = write(checks, out, "primary")
    write(yearly, out, "yearly")
    write(coverage, out, "coverage")
    for source, e in events.items():
        print(source)
        x = result[(result.fee == 10) & (result.source == source)]
        print(
            x[
                [
                    "period",
                    "signals",
                    "returns",
                    "paired",
                    "days",
                    "event_day",
                    "peer_day",
                    "pair",
                    "ci_lo",
                    "ci_hi",
                    "held",
                ]
            ]
            .round(5)
            .to_string(index=False)
        )
    a, b = events.values()
    k = ["date", "symbol"]
    early = a[(a.event == PRIMARY) & (a.date <= "2024-07-03")]
    check = b[b.event == PRIMARY]
    overlap = early.merge(
        check, how="outer", on=k, suffixes=("_a", "_b"), indicator=True
    )
    both = overlap[overlap._merge == "both"]
    paired = (both.raw20_a - both.raw20_b).abs()
    cross = [
        {
            "left": len(early),
            "right": len(check),
            "common": len(both),
            "common_20": paired.count(),
            "median_abs_20": paired.median(),
            "p95_abs_20": paired.quantile(0.95),
            "max_abs_20": paired.max(),
            "direction_20": (
                both.dropna(subset=["raw20_a", "raw20_b"]).eval("raw20_a * raw20_b > 0")
            ).mean(),
        }
    ]
    write(cross, out, "overlap")
    write(
        [
            dict(route=route, **summary(e))
            for route, e in a[a.event == PRIMARY].groupby("route")
        ],
        out,
        "routes",
    )
    etfs = pd.read_csv(src / "etf_events.csv.gz")
    base = pd.read_csv(src / "etf_baseline.csv.gz")
    market = []
    for sym, bm in base.groupby("symbol"):
        for code in CODES:
            z = etfs[(etfs.symbol == sym) & (etfs.event == code)]
            s = net(z.raw20.dropna())
            market.append(
                {
                    "symbol": sym,
                    "event": code,
                    "first": bm.date.min(),
                    "last": bm.date.max(),
                    "observations": len(z),
                    "returns": len(s),
                    "mean20": s.mean(),
                    "median20": s.median(),
                    "win": (s > 0).mean(),
                    "held": z.held.mean(),
                    "baseline": net(bm.raw20).mean(),
                }
            )
    write(market, out, "etfs")
    etfs[
        [
            "date",
            "symbol",
            "start",
            "event",
            "route",
            "raw5",
            "raw20",
            "raw60",
            "held",
            "mae",
        ]
    ].to_csv(out / "market_events.csv", index=False, float_format="%.10g")
    return result


if __name__ == "__main__":
    p = ArgumentParser()
    p.add_argument("src", type=Path)
    p.add_argument("out", type=Path)
    a = p.parse_args()
    evaluate(a.src, a.out)
