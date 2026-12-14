"""Frozen study per docs/regime-protocol-v4.md. Run train and evaluate separately."""

import argparse
import hashlib
import io
import json
from pathlib import Path
import sys
import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.regime_model import trend, weights, CANDIDATES, BASELINES

TRAIN_END = "2018-12-31"
END = "2026-12-11"
PROTOCOL = Path(__file__).resolve().parents[2] / "docs/regime-protocol-v4.md"


def sha(b):
    return hashlib.sha256(b).hexdigest()


def load(path, end):
    # The training pass filters text records before parsing the data frame.
    raw = path.read_bytes().splitlines(keepends=True)
    buf = b"".join([raw[0]] + [s for s in raw[1:] if s[:10].decode() <= end])
    df = pd.read_csv(io.BytesIO(buf), index_col="date", parse_dates=["date"])
    if (
        df.index.max() != pd.Timestamp(end)
        or not df.index.is_unique
        or not df.index.is_monotonic_increasing
    ):
        raise ValueError("Bad input calendar")
    assets = ["SPY", "QQQ", "IEF"]
    for asset in assets:
        for col in ("open", "close"):
            x = df[asset + "_" + col].loc["2002-07-30":]
            if not (np.isfinite(x) & (x > 0)).all():
                raise ValueError("Missing ETF data")
    if not df.IRX.dropna().between(-5, 30).all():
        raise ValueError("Bill rate out of bounds")
    return df, sha(buf)


def run(df, rule, start, bps=10, period=200):
    # From each open to the following open. Last interval ends at final close.
    dates = df.index
    opens = df[["SPY_open", "QQQ_open", "IEF_open"]].to_numpy()
    closes = df[["SPY_close", "QQQ_close", "IEF_close"]].to_numpy()
    mean = df.SPY_close.rolling(period).mean().to_numpy()
    bond = df.IEF_close.rolling(100).mean().to_numpy()
    rates = df.IRX.to_numpy() / 100
    capital = 1.0
    nav = np.array([0.0, 0.0, 0.0, capital])
    previous = None
    rows = []
    buffered_bull = False
    rate = 0.0
    rate_date = None
    for i in range(1, len(dates)):
        t = dates[i]
        prior = dates[i - 1]
        name = rule if isinstance(rule, str) else rule.get(t.year, "A")
        if np.isfinite(rates[i - 1]):
            rate = rates[i - 1]
            rate_date = prior
        if np.isfinite(mean[i - 1]):
            buffered_bull = trend(closes[i - 1, 0], mean[i - 1], buffered_bull, 0.01)
            bull = buffered_bull if name == "E" else closes[i - 1, 0] > mean[i - 1]
        if t.year < start:
            continue
        if not np.isfinite(mean[i - 1]) or not np.isfinite(bond[i - 1]):
            raise ValueError("Incomplete signal window")
        w = weights(name, bull, closes[i - 1, 2] > bond[i - 1])
        initial = nav.sum()
        fees = turnover = 0.0
        if w != previous or (name != "SPY" and t.month != prior.month):
            target = np.asarray(w)
            for _ in range(7):
                turnover = np.abs((initial - fees) * target[:3] - nav[:3]).sum()
                fees = turnover * bps / 10000
            nav = target * (initial - fees)
        previous = w
        last = i == len(dates) - 1
        days = 0 if last else (dates[i + 1] - t).days
        nav[:3] *= (closes[i] if last else opens[i + 1]) / opens[i]
        if rate_date is not None and (t - rate_date).days <= 7:
            nav[3] *= 1 + days * rate / (360 - 91 * rate)
        rows.append(
            (
                t,
                name,
                "BULL" if bull else "BEAR",
                nav.sum() / initial - 1,
                turnover / initial,
                fees / initial,
                nav.sum(),
                *w,
            )
        )
    return pd.DataFrame(
        rows,
        columns=[
            "date",
            "model",
            "side",
            "return",
            "turnover",
            "fee",
            "nav",
            "SPY",
            "QQQ",
            "IEF",
            "bills",
        ],
    ).set_index("date")


def stats(r):
    years = ((r.index[-1] - r.index[0]).days + 1) / 365.2425
    path = np.r_[1.0, (1 + r["return"].to_numpy()).cumprod()]
    dd = 1 - path / np.maximum.accumulate(path)
    return dict(
        sessions=len(r),
        cagr=100 * (path[-1] ** (1 / years) - 1),
        max_dd=100 * dd.max(),
        total=100 * (path[-1] - 1),
        vol=100 * r["return"].std() * np.sqrt(252),
        turnover=r.turnover.sum() / years,
        rebalance_days=int((r.turnover > 1e-9).sum()),
    )


def choose(df):
    rows = []
    for name in CANDIDATES:
        metrics = stats(run(df, name, 2003, 25))
        rows.append(
            dict(rule=name, score=metrics["cagr"] - 0.25 * metrics["max_dd"], **metrics)
        )
    return max(rows, key=lambda r: r["score"])["rule"], rows


def lock(df, digest):
    if df.index.max() > pd.Timestamp(TRAIN_END):
        raise ValueError("Holdout cannot enter training")
    choices = {}
    trials = []
    for year in range(2010, 2020):
        side = df[df.index.year < year]
        winner, details = choose(side)
        choices[year] = winner
        trials.extend(
            dict(next_year=year, selected=r["rule"] == winner, **r) for r in details
        )
    walk = {c: run(df, choices, 2010, c) for c in (10, 25)}
    return dict(
        protocol=sha(PROTOCOL.read_bytes()),
        training_data=digest,
        cutoff=TRAIN_END,
        selected=choices[2019],
        choices=choices,
        train_trials=trials,
        walk={str(c): stats(frame) for c, frame in walk.items()},
    ), walk


def main():
    p = argparse.ArgumentParser()
    p.add_argument("task", choices=["train", "evaluate"])
    p.add_argument("csv", type=Path)
    p.add_argument("output", type=Path)
    args = p.parse_args()
    out = args.output
    out.mkdir(exist_ok=True, parents=True)
    train, digest = load(args.csv, TRAIN_END)
    locked = out / "lock.json"
    if args.task == "train":
        frozen, walk = lock(train, digest)
        locked.write_text(json.dumps(frozen, indent=2, default=float, allow_nan=False))
        for c, frame in walk.items():
            frame.to_csv(out / f"walk-{c}.csv")
        print(frozen["choices"], frozen["walk"])
        return
    evaluate(args.csv, out, locked, digest)


def intervals(selected, spy):
    # Paired circular moving-block bootstrap, Bonferroni 5-candidate intervals.
    a, b = (np.log1p(row["return"].to_numpy()) for row in (selected, spy))
    rng = np.random.default_rng(20261214)
    n = len(a)
    years = ((selected.index[-1] - selected.index[0]).days + 1) / 365.2425
    draws = []
    for _ in range(50):
        start = rng.integers(n, size=(100, (n + 62) // 63))
        ix = ((start[:, :, None] + np.arange(63)) % n).reshape(100, -1)[:, :n]
        x, y = (100 * np.expm1(v[ix].sum(axis=1) / years) for v in (a, b))
        draws.extend(zip(x, x - y))
    return dict(
        zip(["cagr", "excess"], np.quantile(draws, [0.005, 0.995], axis=0).T.tolist())
    )


def evaluate(csv, out, locked, digest):
    frozen = json.loads(locked.read_text())
    assert (
        frozen["protocol"] == sha(PROTOCOL.read_bytes())
        and frozen["training_data"] == digest
    )
    assert frozen["cutoff"] == TRAIN_END and frozen["selected"] in CANDIDATES
    selected = frozen["selected"]
    df, hash_all = load(csv, END)
    results = dict(
        selected=selected,
        cutoff=TRAIN_END,
        end=END,
        input_sha256=hash_all,
        walk=frozen["walk"],
    )
    tables = []
    annual = []
    segments = []
    for group, start in [("full", 2003), ("holdout", 2019)]:
        result = results[group] = {}
        models = list(BASELINES + CANDIDATES) + ["MA180", "MA220"]
        for code in models:
            is_near = code.startswith("MA")
            rule = selected if is_near else code
            window = int(code[2:]) if is_near else 200
            metrics = result[code] = {}
            for cost in (10, 25):
                r = run(df, rule, start, cost, window)
                score = stats(r)
                metrics[str(cost)] = score
                tables.append(dict(period=group, rule=code, cost=cost, **score))
                for year, yearframe in r.groupby(r.index.year):
                    annual.append(
                        dict(
                            period=group,
                            rule=code,
                            cost=cost,
                            year=year,
                            net_pct=100 * ((yearframe["return"] + 1).prod() - 1),
                        )
                    )
                for side, part in r.groupby("side"):
                    segments.append(
                        dict(
                            period=group,
                            rule=code,
                            cost=cost,
                            side=side,
                            sessions=len(part),
                            net_pct=100 * ((part["return"] + 1).prod() - 1),
                            contribution_log_pct=100 * np.log1p(part["return"]).sum(),
                        )
                    )
                if code in (selected, "SPY"):
                    r.to_csv(out / f"{group}-{code}-{cost}.csv")
                if group == "holdout" and cost == 10:
                    if code == "SPY":
                        spy = r
                    if code == selected:
                        chosen = r
    results["interval99"] = intervals(chosen, spy)
    results["passed"] = all(
        results["holdout"][selected][k]["cagr"] >= 20 for k in ("10", "25")
    )
    for table, name in (
        (tables, "summary"),
        (annual, "annual"),
        (segments, "segments"),
    ):
        pd.DataFrame(table).to_csv(out / (name + ".csv"), index=False)
    (out / "report.json").write_text(json.dumps(results, indent=2, allow_nan=False))
    print("Frozen rule", selected, results["passed"], results["interval99"])
    print(pd.DataFrame(tables).round(3).to_string(index=False))


if __name__ == "__main__":
    main()
