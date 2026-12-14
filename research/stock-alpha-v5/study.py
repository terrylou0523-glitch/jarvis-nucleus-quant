"""Frozen monthly cross-sections, diagnostic event study and constrained pass/fail report."""

from pathlib import Path
import argparse
import numpy as np
import pandas as pd

FACTORS = ["revision", "flow", "sector", "accel"]
HORIZONS = [5, 21, 63]
SEED = 20261214


def stage(month):
    return (
        "early" if month < "2019-01" else "repeat" if month < "2023-01" else "holdout"
    )


def inference(values):
    x = np.array(values, float)
    n = len(x)
    if n < 2:
        return np.nan, np.nan, 1.0
    starts = np.random.default_rng(SEED).integers(n, size=(5000, (n + 5) // 6))
    idx = ((starts[:, :, None] + np.arange(6)) % n).reshape(5000, -1)[:, :n]
    draws = x[idx].mean(axis=1)
    lo, hi = np.quantile(draws, [0.025, 0.975])
    p = (1 + ((draws - x.mean()) >= x.mean()).sum()) / 5001
    return lo, hi, p


def holm(p):
    order = np.argsort(p)
    out = np.ones(len(p))
    out[order] = np.minimum(
        1, np.maximum.accumulate(np.asarray(p)[order] * np.arange(len(p), 0, -1))
    )
    return out


def groups(q, f):
    q = q[q[f].notna()].sort_values([f, "ticker"]).copy()
    if len(q) < 50:
        return None
    if f == "sector":
        hi = q.sector >= 10
        lo = q.sector <= 2
    else:
        size = len(q) // 5
        hi = q.index.isin(q.index[-size:])
        lo = q.index.isin(q.index[:size])
    if not hi.any() or not lo.any():
        return None
    q["high"] = hi
    q["low"] = lo
    return q


def control(q, f):
    # Coefficient on high in the extreme samples (low is the reference).
    d = q[q.high | q.low]
    x = d[["mom", "volatility"]].assign(log_adv=np.log(d.adv))
    x = ((x - x.mean()) / x.std().replace(0, 1)).to_numpy()
    if f != "sector":
        fixed = pd.get_dummies(d.industry, drop_first=True, dtype=float)
        x = np.column_stack((x, fixed))
    x = np.column_stack((np.ones(len(d)), x))
    h = d.high.to_numpy(float)
    res = h - x @ np.linalg.lstsq(x, h, rcond=None)[0]
    return res @ d.ret / (res @ res) if res @ res > 1e-9 else np.nan


def net(q, cost):
    return np.where(q.no_entry, 0, (1 + q.ret) * (1 - cost) / (1 + cost) - 1).mean()


def evaluate(panel):
    rows = []
    events = []
    covers = []
    prev = {}
    last = {}
    for month, x in panel.groupby("month", sort=True):
        info = dict(
            month=month,
            roster=x.roster.iloc[0],
            eligible=len(x),
            former=x.former.iloc[0],
            former_eligible=x.ex_member.sum(),
            no_entry=x.no_entry.sum(),
            no_exit=x.no_exit.sum(),
        )
        for f in FACTORS:
            info[f] = x[f].count() if f in x else 0
            q = groups(x, f) if f in x else None
            if q is None:
                prev[f] = set()
                continue
            new = q[q.high & q.ticker.isin(prev.get(f, set()))]
            prev[f] = set(q.ticker[~q.high])
            if month < "2015-01":
                continue
            h = q[q.high]
            l = q[q.low]
            rows.append(
                dict(
                    factor=f,
                    month=month,
                    n=len(q),
                    n_high=len(h),
                    n_low=len(l),
                    high=h.ret.mean(),
                    low=l.ret.mean(),
                    spread=h.ret.mean() - l.ret.mean(),
                    controlled=control(q, f),
                    top_net=net(h, 0.001),
                    stress=net(h, 0.0025),
                    base_net=net(q, 0.001),
                    spy=q.spy.iloc[0],
                    no_entry=q.no_entry.sum(),
                    no_exit=q.no_exit.sum(),
                    high_no_entry=h.no_entry.sum(),
                    high_no_exit=h.no_exit.sum(),
                    low_no_exit=l.no_exit.sum(),
                    base_gross=q.ret.mean(),
                    median_spread=h.ret.median() - l.ret.median(),
                    censored=h.ret[~h.no_exit].mean() - l.ret[~l.no_exit].mean(),
                )
            )
            for z in new.itertuples():
                if z.session - last.get((f, z.ticker), -10000) < 63:
                    continue
                last[f, z.ticker] = z.session
                for days in HORIZONS:
                    v = getattr(z, "event" + str(days))
                    if np.isfinite(v):
                        events.append(
                            dict(
                                factor=f,
                                ticker=z.ticker,
                                month=month,
                                horizon=days,
                                excess=v,
                            )
                        )
        if month >= "2015-01":
            covers.append(info)
    return pd.DataFrame(rows), pd.DataFrame(events), pd.DataFrame(covers)


def compound(ret, annualize=True):
    value = (1 + np.asarray(ret)).prod()
    return value ** (12 / len(ret) if annualize else 1) - 1


def stats(q, market, annualize=True):
    period = market.loc[q.month.min() : q.month.max()]
    assert len(period) == len(pd.period_range(q.month.min(), q.month.max(), freq="M"))
    r = q.set_index("month")[["top_net", "base_net", "stress", "high"]].reindex(
        period.index, fill_value=0
    )
    wealth = np.r_[1, (1 + q.top_net).cumprod()]
    return dict(
        n=len(q),
        span=len(period),
        first=q.month.min(),
        last=q.month.max(),
        spread=q.spread.mean(),
        controlled=q.controlled.mean(),
        win_months=(q.spread > 0).mean(),
        top_net=compound(r.top_net, annualize),
        stress=compound(r.stress, annualize),
        base_net=compound(r.base_net, annualize),
        spy_cagr=compound(period, annualize),
        mdd=(wealth / np.maximum.accumulate(wealth) - 1).min(),
        median_spread=q.median_spread.mean(),
        censored=q.censored.mean(),
        gross=compound(r.high, annualize),
        active=q.n_high.mean(),
        high_no_exit=q.high_no_exit.sum(),
        low_no_exit=q.low_no_exit.sum(),
    )


def summarize(monthly, events, phase):
    market = monthly.groupby("month").spy.first().sort_index()
    segments = []
    annual = []
    summary = []
    out_events = []
    for f in FACTORS:
        m = monthly[monthly.factor == f]
        if m.empty:
            summary.append(dict(factor=f, n=0, p=1, pass_gate=False, pass_target=False))
            continue
        years = m.month.str[:4]
        means = m.groupby(years).spread.mean()
        best = means.idxmax()
        for y, g in m.groupby(years):
            annual.append(dict(factor=f, year=y, **stats(g, market, False)))
        e = events[events.factor == f]
        stage_stats = {}
        for s in ["early", "repeat", "holdout", "full"]:
            q = m if s == "full" else m[m.month.map(stage) == s]
            if q.empty:
                continue
            res = stats(q, market)
            segments.append(dict(factor=f, segment=s, **res))
            stage_stats[s] = res
            a = e if s == "full" else e[e.month.map(stage) == s]
            for horizon, g in a.groupby("horizon"):
                v = g.groupby("month").excess.mean()
                out_events.append(
                    dict(
                        factor=f,
                        segment=s,
                        horizon=horizon,
                        n=len(g),
                        months=len(v),
                        excess=v.mean(),
                        win=(v > 0).mean(),
                        win_stock=(g.excess > 0).mean(),
                    )
                )
        lo, hi, p = inference(m.spread)
        ex = m.spread[years != best].mean()
        hold = stage_stats.get("holdout")
        positive = (means > 0).sum()
        enough = all(
            s in stage_stats
            and stage_stats[s]["n"] >= 30
            and stage_stats[s]["spread"] > 0
            for s in ("early", "repeat", "holdout")
        )
        # Never claim a 43-month net CAGR when any holdout month is missing.
        complete = phase == "final" and hold is not None and hold["n"] == 43
        gate = (
            complete
            and enough
            and positive * 3 >= 2 * len(means)
            and ex > 0
            and m.controlled.mean() > 0
            and hold["top_net"] > max(hold["base_net"], hold["spy_cagr"])
        )
        target = complete and min(hold["top_net"], hold["stress"]) >= 0.20
        summary.append(
            dict(
                factor=f,
                n=len(m),
                spread=m.spread.mean(),
                lo=lo,
                hi=hi,
                # The archival EPS proxy lacks a verified accounting basis and currency.
                p=1.0 if f == "revision" else p,
                diagnostic_p=p,
                positive_years=positive,
                years=len(means),
                best_year=best,
                ex_best=ex,
                controlled=m.controlled.mean(),
                pass_gate=bool(gate),
                pass_target=bool(target),
            )
        )
    s = pd.DataFrame(summary)
    s["holm"] = holm(s.p)
    s["pass_gate"] &= s.holm < 0.05
    return dict(
        summary=s,
        segments=pd.DataFrame(segments),
        annual=pd.DataFrame(annual),
        events=pd.DataFrame(out_events),
    )


def run(path, phase):
    p = pd.read_csv(path, low_memory=False)
    assert p.month.max() == ("2022-12" if phase == "initial" else "2026-07")
    assert p.month.min() == "2014-12" and p.month.nunique() == (
        97 if phase == "initial" else 140
    )
    assert (p.signal < p.entry).all() and (p.entry < p.exit).all()
    assert not p.duplicated(["ticker", "month"]).any()
    monthly, ev, coverage = evaluate(p)
    out = summarize(monthly, ev, phase)
    out.update(monthly=monthly, coverage=coverage)
    return out


def save(data, folder):
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    for key, v in data.items():
        v.to_csv(folder / (key + ".csv"), index=False, float_format="%.12g")


if __name__ == "__main__":
    a = argparse.ArgumentParser()
    a.add_argument("phase", choices=["initial", "final"])
    args = a.parse_args()
    data = run(args.phase + ".csv.gz", args.phase)
    save(data, "initial" if args.phase == "initial" else "results")
    print(data["summary"].to_string(index=False))
    print(data["segments"].to_string(index=False))
