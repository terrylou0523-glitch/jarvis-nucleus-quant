"""Descriptive and paired reversal statistics. Years, not events, are resampled."""

import numpy as np
import pandas as pd
from bottom16 import FEES, RULES, H
from inputs16 import OUT
from source16 import ABROAD, INDICES, USA

SEED = 20261215
ITER = 10000


def subsets(df):
    for k in USA + ABROAD + INDICES + ("FRED_GSPC", "FRED_IXIC"):
        yield k, df.loc[df.symbol == k]
    for pool in ("us", "overseas", "member"):
        x = df[df.pool == pool]
        yield pool, x
        if pool != "member":
            yield pool + "_before2010", x[x.onset < "2010"]
            yield pool + "_from2010", x[x.onset >= "2010"]
        yield pool + "_before2020", x[x.onset < "2020"]
        yield pool + "_from2020", x[x.onset >= "2020"]
        if pool == "member":
            for state in ("up", "down"):
                yield pool + "_start_" + state, x[x.start_state == state]


def summer(df, n, rate, only_spaced=False):
    s = df["status" + str(n)]
    signals = df.day.notna()
    selected = df.spaced if only_spaced else signals
    positives = df.loc[selected]
    x = df[(s == "complete") & selected]
    a = str(n)
    r = x[("return" if rate == 25 else "net50") + a]
    ok = x["held" + a]
    mae = x["mae" + a]
    joint = ok.eq(1) & r.gt(0)
    missing = (selected & s.isin(["gap", "series_end"])).sum()
    available = positives["held" + a].dropna()
    return dict(
        horizon=n,
        bp=rate,
        spaced=only_spaced,
        observations=len(df),
        signals=int(signals.sum()),
        no_signal=int((s == "no_signal").sum()),
        open=int((s == "open").sum()),
        selected=int(selected.sum()),
        pending=int((selected & s.eq("pending")).sum()),
        gaps=int((selected & s.eq("gap")).sum()),
        ends=int((selected & s.eq("series_end")).sum()),
        count=len(r),
        held_count=len(available),
        held_hits=int(available.sum()),
        held=available.mean(),
        held_complete=ok.mean(),
        win=r.gt(0).mean(),
        wins=r.gt(0).sum(),
        joint=joint.mean(),
        joint_hits=int(joint.sum()),
        ret=r.mean(),
        median_ret=r.median(),
        worst=r.min(),
        mae=mae.mean(),
        mae_p10=mae.quantile(0.1),
        worst_mae=mae.min(),
        loss10=x["adverse10" + a].mean(),
        delay=x.delay.median(),
        low_age=x.age.median(),
        move=x.missed.median(),
        joint_missing_loss=joint.sum() / (len(r) + missing)
        if len(r) + missing
        else np.nan,
        ret_missing_loss=(r.sum() - missing) / (len(r) + missing)
        if len(r) + missing
        else np.nan,
        days=x.day.nunique(),
        years=x.day.str[:4].nunique(),
        max_same_day=x.day.value_counts().max(),
    )


def pair(x, b, n=63):
    # One-to-one within the original drawdown episode, never by eventual trough.
    keys = ["symbol", "onset"]
    x = x.set_index(keys)
    b = b.set_index(keys)
    assert x.index.is_unique and b.index.is_unique
    a = str(n)
    x = x[x["status" + a] == "complete"]
    y = b.loc[x.index]
    assert y["status" + a].eq("complete").all()
    s = pd.DataFrame(index=x.index)
    s["delay"] = x.delay
    s["missed"] = x.missed
    s["waited_out"] = (x.delay >= n).astype(int)
    s["cushion"] = x.cushion
    s["dropped10"] = x["adverse10" + a]
    s["base_day"] = y.day
    s["day"] = x.day
    s["state"] = x.state
    s["year"] = x.index.get_level_values("onset").str[:4].astype(int)
    for name in (
        "held",
        "joint",
        "return",
        "mae",
        "common",
        "adverse10",
        "net50",
        "win",
        "joint50",
    ):

        def get(t):
            if name == "win":
                return t["return" + a].gt(0).astype(float)
            if name == "joint50":
                return (t["held" + a].eq(1) & t["net50" + a].gt(0)).astype(float)
            return t[name + a]

        s[name] = get(x)
        s["base_" + name] = get(y)
        s["delta_" + name] = s[name] - s["base_" + name]
    return s


def measure(group, rule, pairs, n):
    d = pairs.select_dtypes(include="number").drop(columns="year").mean().to_dict()
    return dict(
        group=group,
        rule=rule,
        horizon=n,
        count=len(pairs),
        years=pairs.year.nunique(),
        days=pairs.day.nunique(),
        max_same_day=pairs.day.value_counts().max(),
        wait_median=pairs.delay.median(),
        move_median=pairs.missed.median(),
        **d,
    )


def resample(group, t, rng):
    cols = [
        "held",
        "joint",
        "win",
        "return",
        "mae",
        "adverse10",
        "common",
        "delta_held",
        "delta_joint",
        "delta_return",
        "delta_mae",
        "delta_common",
        "delta_win",
        "delta_adverse10",
    ]
    y = t.groupby("year")[cols].sum()
    size = t.groupby("year").size().to_numpy()
    assert len(y) > 1 and not t[cols].isna().any().any()
    weights = rng.multinomial(len(y), np.ones(len(y)) / len(y), size=ITER)
    results = (weights @ y.to_numpy()) / (weights @ size)[:, None]
    low, high = np.quantile(results, [0.025, 0.975], axis=0)
    for j, key in enumerate(cols):
        yield dict(
            group=group,
            n=len(t),
            years=len(y),
            metric=key,
            observed=t[key].mean(),
            p025=low[j],
            p975=high[j],
            positive=(results[:, j] > 0).mean(),
            excl_one_year_low=((y[key].sum() - y[key]) / (len(t) - size)).min(),
            excl_one_year_high=((y[key].sum() - y[key]) / (len(t) - size)).max(),
            iterations=ITER,
        )


def table(rows, name):
    pd.DataFrame(rows).to_csv(OUT / (name + ".csv"), index=False, float_format="%.10g")


def main():
    df = pd.read_csv(
        OUT / "events.csv.gz",
        dtype={"symbol": str},
        keep_default_na=False,
        na_values=[""],
    )
    rng = np.random.default_rng(SEED)
    summary = []
    paired = []
    blocks = []
    years = []
    dynamic = []
    fixed = []
    for g, z in subsets(df):
        baseline = z[z.rule == "dip"]
        for method in RULES:
            x = z[z.rule == method]
            for n in H:
                for rate in FEES:
                    summary.append(dict(group=g, rule=method, **summer(x, n, rate)))
                if method != "dip":
                    t = pair(x, baseline, n)
                    paired.append(measure(g, method, t, n))
                    if (
                        method == "confirm"
                        and n == 63
                        and len(t) > 2
                        and t.year.nunique() > 1
                    ):
                        blocks.extend(resample(g, t, rng))
                        for year, s in t.groupby("year"):
                            years.append(
                                dict(
                                    year=year,
                                    group=g,
                                    n=len(s),
                                    days=s.day.nunique(),
                                    **s[
                                        [
                                            "held",
                                            "joint",
                                            "win",
                                            "return",
                                            "mae",
                                            "base_held",
                                            "base_joint",
                                            "base_return",
                                            "delta_held",
                                            "delta_joint",
                                            "delta_return",
                                            "delta_common",
                                        ]
                                    ]
                                    .mean()
                                    .to_dict(),
                                )
                            )
                        if g in ("us", "member", "overseas"):
                            for k, s in t.groupby("state"):
                                dynamic.append(
                                    measure(g + "_at_signal_" + k, method, s, 63)
                                )
                            daymeans = t.groupby("day")[
                                [
                                    "held",
                                    "joint",
                                    "return",
                                    "mae",
                                    "base_held",
                                    "base_joint",
                                    "base_return",
                                    "base_mae",
                                    "delta_common",
                                ]
                            ].mean()
                            dynamic.append(
                                dict(
                                    group=g + "_equal_signal_day",
                                    count=len(daymeans),
                                    **daymeans.mean().to_dict(),
                                )
                            )
            summary.append(dict(group=g, rule=method, **summer(x, 63, 25, True)))
            if g in ("SPY", "us", "overseas", "GSPC", "HSI", "EWH", "member"):
                xx = x.set_index(["symbol", "onset"])
                yy = baseline.set_index(["symbol", "onset"]).loc[xx.index]
                valid = xx.common63.notna() & yy.common63.notna()
                fixed.append(
                    dict(
                        group=g,
                        rule=method,
                        n=valid.sum(),
                        left_out=len(valid) - valid.sum(),
                        opportunity=xx.common63[valid].mean(),
                        direct=yy.common63[valid].mean(),
                        no_position=((xx.delay.isna() | xx.delay.ge(63)) & valid).sum(),
                        difference=(xx.common63 - yy.common63)[valid].mean(),
                    )
                )
    table(summary, "reversal_grid")
    table(paired, "reversal_pairs")
    table(blocks, "reversal_blocks")
    table(years, "reversal_years")
    table(dynamic, "reversal_regime")
    table(fixed, "reversal_common")
    print(pd.DataFrame(fixed).query("rule=='confirm'").round(4).to_string(index=False))


if __name__ == "__main__":
    main()
