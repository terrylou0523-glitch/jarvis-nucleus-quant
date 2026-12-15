"""Point-in-time event replay. Share rules with the production adapter."""

import argparse
from pathlib import Path

import numpy as np
import pandas as pd
from data import END, MULTIPLE, START, build, market, wyckoff

HORIZONS = (5, 20, 60)


def paths(values):
    op, hi, lo, cl, _volume = values.transpose(2, 0, 1)
    ok = np.isfinite(values).all(axis=2) & (values > 0).all(axis=2)
    ok &= (hi >= np.maximum(op, cl)) & (lo <= np.minimum(op, cl))
    with np.errstate(invalid="ignore", divide="ignore"):
        jump = cl[1:] / cl[:-1]
    cut = (jump < 0.5) | (jump > 1.50)
    return ok, cut


def walk(days, names, member, values, begin=START, end=END):
    mask, cut = paths(values)
    observations = []
    valid = np.zeros_like(member)
    advanced = np.zeros_like(member)
    trend = np.zeros_like(member, dtype=np.int8)
    strings = days.tolist()
    for j, sym in enumerate(names):
        rows = values[:, j].tolist()
        tape = [
            wyckoff.Bar(d, *bar) if flag else None
            for d, bar, flag in zip(strings, rows, mask[:, j])
        ]
        seen = set()
        for i, state, x in wyckoff.replay(tape):
            if not member[i, j] or not begin <= strings[i] <= end:
                continue
            valid[i, j] = True
            advanced[i, j] = state.phase in ("D", "E")
            trend[i, j] = "-XABCDE".index(state.phase)
            if state.phase == "-" or state.events[-1].day != strings[i]:
                continue
            mark = state.events[-1]
            anchor = state.events[0].day
            key = (anchor, mark.code)
            if key in seen:
                continue
            seen.add(key)
            prior = [e.code for e in state.events]
            assert mark.day == strings[i] and all(
                e.day <= mark.day for e in state.events
            )
            observations.append(
                {
                    "i": i,
                    "j": j,
                    "symbol": sym,
                    "date": strings[i],
                    "start": anchor,
                    "phase": state.phase,
                    "event": mark.code,
                    "age": state.age,
                    "route": "test"
                    if "TEST" in prior
                    else "spring"
                    if "SPRING" in prior
                    else "higher"
                    if "HL" in prior
                    else "direct",
                    "support": state.support,
                    "resistance": state.resistance or np.nan,
                    "entry_close": x.bar.close,
                    "volume_ratio": mark.rv,
                    "spread_ratio": mark.spread,
                }
            )
    return pd.DataFrame(observations), valid, advanced, trend, mask, cut


def features(values, eligible):
    close = pd.DataFrame(values[:, :, 3])
    r = close.pct_change(fill_method=None)
    scores = [
        close / close.shift(20) - 1,
        close / close.rolling(40).max() - 1,
        r.rolling(20).std(),
    ]
    return np.stack(
        [f.where(eligible).rank(axis=1, pct=True).to_numpy() for f in scores], axis=2
    )


def match(events, names, valid, advanced, features):
    ids = np.array([MULTIPLE.get(s, s) for s in names])
    peers = np.full((len(events), 5), -1, dtype=int)
    dist = np.full(len(events), np.nan)
    for k, e in enumerate(events.itertuples()):
        i, j = e.i, e.j
        keep = valid[i] & ~advanced[i] & (ids != ids[j])
        idx = np.flatnonzero(keep)
        if len(idx) < 5:
            continue
        d = ((features[i, idx] - features[i, j]) ** 2).sum(axis=1)
        # Deterministic ticker order for exact ties. Do not select using future data.
        rank = d.argsort(kind="stable")
        group = set()
        for order in rank:
            h = idx[order]
            if ids[h] not in group:
                peers[k, len(group)] = h
                group.add(ids[h])
            if len(group) == 5:
                break
        if len(group) < 5:
            peers[k] = -1
            continue
        dist[k] = float(
            np.sqrt(((features[i, peers[k]] - features[i, j]) ** 2).sum(axis=1)).mean()
        )
    return peers, dist


def measure(vals, i, j, h, ok, cut):
    if (
        i + h >= len(vals)
        or j < 0
        or not ok[i + 1 : i + h + 1, j].all()
        or cut[i : i + h, j].any()
    ):
        return np.nan
    return vals[i + h, j, 3] / vals[i + 1, j, 0] - 1


def score(events, values, mask, cut, days, spy, peers=None):
    spyok, spycut = paths(spy)
    results = []
    for n, e in enumerate(events.itertuples()):
        i, j = e.i, e.j
        row = {}
        for h in HORIZONS:
            r = measure(values, i, j, h, mask, cut)
            row[f"ripe{h}"] = i + h < len(days)
            row[f"raw{h}"] = r
            row[f"spy{h}"] = measure(spy, i, 0, h, spyok, spycut)
            if peers is not None:
                cc = [measure(values, i, k, h, mask, cut) for k in peers[n]]
                row[f"peer{h}"] = float(np.mean(cc))
                if h == 20:
                    row.update({f"p{m}": v for m, v in enumerate(cc)})
            if h == 20 and np.isfinite(r):
                window = values[i + 1 : i + h + 1, j, :]
                row["held"] = int(window[:, 3].min() >= e.support)
                row["mae"] = window[:, 2].min() / window[0, 0] - 1
                row["next"] = window[0, 0]
                row["exit"] = window[-1, 3]
        results.append(row)
    return pd.concat([events.reset_index(drop=True), pd.DataFrame(results)], axis=1)


def write(frame, root, name):
    frame.to_csv(
        root / name,
        index=False,
        float_format="%.10g",
        compression={"method": "gzip", "mtime": 0} if name.endswith(".gz") else None,
    )


def stocks(raw, folder, dest, tag, cache=None):
    primary = tag == "main"
    if not cache or not (cache / (tag + ".npz")).exists():
        if not raw:
            raise ValueError("A precomputed price panel is required")
        days, names, member, values = build(raw, primary)
        if cache:
            cache.mkdir(exist_ok=True, parents=True)
            np.savez(
                cache / (tag + ".npz"),
                days=days,
                names=names,
                member=member,
                bars=values,
            )
    else:
        f = np.load(cache / (tag + ".npz"))
        days, names, member, values = (
            f["days"],
            f["names"].tolist(),
            f["member"],
            f["bars"],
        )
    marketdays, etfs = market(folder)
    ids = np.searchsorted(marketdays, days)
    assert np.array_equal(marketdays[ids], days)
    spy = etfs[ids, :1]
    events, valid, advanced, trend, ok, cut = walk(days, names, member, values)
    print(tag, "replay", len(events), valid.sum(), flush=True)
    feats = features(values, valid)
    peers, dist = match(events, names, valid, advanced, feats)
    if (peers < 0).any():
        raise ValueError("Missing peers")
    events["controls"] = [" ".join(names[j] for j in x) for x in peers]
    events["distance"] = dist
    events["ever_removed"] = [int(not active) for active in member[-1, events.j]]
    coverage = pd.DataFrame(
        {
            "date": days,
            "members": member.sum(axis=1),
            "daily": (ok & member).sum(axis=1),
            "eligible": valid.sum(axis=1),
            "advanced": advanced.sum(axis=1),
        }
    )
    for k, phase in enumerate("-XABCDE"):
        coverage[phase] = (valid & (trend == k)).sum(axis=1)
    write(
        coverage[(coverage.date >= START) & (coverage.date <= END)],
        dest,
        tag + "_coverage.csv",
    )
    out = score(events, values, ok, cut, days, spy, peers)
    out["horizon20"] = [days[i + 20] if i + 20 < len(days) else "" for i in out.i]
    out = out.sort_values(["date", "symbol"])
    write(out, dest, tag + "_events.csv.gz")
    print(tag, "saved", len(out), flush=True)


def etf_replay(folder, dest):
    days, etfs = market(folder)
    ev, valid, _, _, ok, cut = walk(
        days,
        wyckoff.MARKET,
        np.ones(etfs.shape[:2], dtype=bool),
        etfs,
        begin="1993-01-01",
        end="2026-12-14",
    )
    out = score(ev, etfs, ok, cut, days, etfs[:, :1])
    write(out, dest, "etf_events.csv.gz")
    baseline = []
    for j, sym in enumerate(wyckoff.MARKET):
        for i in np.flatnonzero(valid[:, j]):
            r = measure(etfs, i, j, 20, ok, cut)
            if np.isfinite(r):
                baseline.append((sym, days[i], r))
    write(
        pd.DataFrame(baseline, columns=["symbol", "date", "raw20"]),
        dest,
        "etf_baseline.csv.gz",
    )


def main():
    p = argparse.ArgumentParser()
    p.add_argument("task", choices=["main", "replication", "market", "all"])
    p.add_argument("--raw", type=Path, default=Path("in"))
    p.add_argument("--etfs", type=Path, default=Path("etfs"))
    p.add_argument("--out", type=Path, default=Path("out"))
    p.add_argument("--cache", type=Path)
    args = p.parse_args()
    args.out.mkdir(exist_ok=True, parents=True)
    for job in ("main", "replication", "market"):
        if args.task in ("all", job):
            if job == "market":
                etf_replay(args.etfs, args.out)
            else:
                stocks(args.raw, args.etfs, args.out, job, args.cache)


if __name__ == "__main__":
    main()
