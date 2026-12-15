"""Causal, first-in-episode events. Forward outcomes live outside the signal engine."""

import json

import numpy as np
import pandas as pd
from app.reversal import RULES, episodes, observe
from inputs16 import DATA, OUT, panel
from source16 import ABROAD, INDICES, USA, series

H = (20, 63, 126)
FEES = (25, 50)
START = "2012-01-01"


def net(gross, bp):
    return gross * (10000 - bp) / (10000 + bp) - 1


def classify(p):
    avg = p.rolling(200).mean()
    return {
        d: ("up" if v > avg[d] else "down") for d, v in p.items() if pd.notna(avg[d])
    }


def windows(mask):
    idx = np.flatnonzero(np.diff(np.r_[False, mask, False].astype(int)))
    return list(zip(idx[::2], idx[1::2]))


def assess(vals, calendar, i, low, n, origin, offset, missing):
    """Floor examined t+1..t+n. Entry t+1, exit t+n+1, net costs both legs.

    Keep the horizon shortfall for the floor and for returns separate.
    """
    entry = i + 1
    end = entry + n
    status = (
        "complete"
        if end < len(vals)
        else ("pending" if offset + end >= len(calendar) else missing)
    )
    v = {"status": status}
    if i + n < len(vals):
        v["held"] = int(min(vals[entry:end]) >= vals[low])
    if status == "complete":
        gross = vals[end] / vals[entry]
        v["mae"] = min(vals[entry : end + 1]) / vals[entry] - 1
        v["mfe"] = max(vals[entry : end + 1]) / vals[entry] - 1
        v["return"] = net(gross, 25)
        v["joint"] = int(v["held"] and v["return"] > 0)
        v["net50"] = net(gross, 50)
        v["adverse10"] = int(v["mae"] <= -0.10)
    # Hold the end date fixed at the first dip's exit. Zero cash yield while waiting.
    fixed = origin + 1 + n
    if fixed < len(vals):
        v["common"] = net(vals[fixed] / vals[entry], 25) if fixed > entry else 0.0
    return {f"{key}{n}": x for key, x in v.items()}


def process(
    symbol, group, calendar, vals, regime, offset=0, member=None, missing="gap"
):
    single = member is not None
    events = episodes(vals, single=single)[0]
    days = calendar[offset : offset + len(vals)]
    for ev in events:
        a = ev.start
        if single and (days[a] < START or not member[a]):
            continue
        stop = ev.end if ev.end is not None else len(vals) - 1
        reason = ev.reason
        if reason == "open" and offset + len(vals) < len(calendar):
            reason = missing
        if single:
            out = np.flatnonzero(~member[a : stop + 1])
            if len(out):
                stop = a + int(out[0]) - 1
                reason = "left_index"
        base = dict(
            pool=group,
            symbol=symbol,
            onset=days[a],
            end=days[stop],
            reason=reason,
            start_state=regime.get(days[a], ""),
            start_offset=offset + a,
        )
        for rule in RULES:
            row = dict(**base, rule=rule)
            mark = ev.marks.get(rule)
            if not mark or mark[0] > stop:
                for n in H:
                    row[f"status{n}"] = "open" if reason == "open" else "no_signal"
                    # Never assign future cash performance to a prematurely censored case.
                    if a + 1 + n < len(vals) and (
                        stop >= a + 1 + n or reason in ("recovered", "expired")
                    ):
                        row[f"common{n}"] = 0.0
                yield row
                continue
            i, low = mark
            row.update(
                day=days[i],
                moment=i + offset,
                state=regime.get(days[i], ""),
                floor=days[low],
                age=i - low,
                delay=i - a,
                advance=vals[i] / vals[low] - 1,
            )
            if i + 1 < len(vals):
                row.update(
                    entry=days[i + 1],
                    missed=vals[i + 1] / vals[a + 1] - 1,
                    cushion=1 - vals[low] / vals[i + 1],
                )
            for n in H:
                row.update(assess(vals, calendar, i, low, n, a, offset, missing))
            yield row


def equity(regime):
    p = panel("sp500")
    m = pd.read_csv(DATA / "members.csv")
    assert set(m.asset).issubset(set(p.labels))
    membership = []
    days = np.array(p.days)
    for asset, rows in m.groupby("asset"):
        j = int(np.flatnonzero(p.labels == asset)[0])
        valid = p.tradeable[:, j]
        # Use membership intervals known on each session and unique tradable lines.
        inside = np.zeros(len(days), dtype=bool)
        for r in rows.itertuples():
            inside |= (days >= r.start) & (days < r.end)
        in_period = inside & (days >= START)
        if not in_period.any():
            continue
        usable = np.zeros(len(days), dtype=bool)
        spans = windows(valid)
        for k, (i, end) in enumerate(spans):
            if end - i < 252 or not inside[i:end].any():
                continue
            r = p.returns[i + 1 : end, j]
            assert np.isfinite(r).all() and np.min(r) > -1, (asset, i, end)
            vals = np.r_[1.0, np.cumprod(1 + r)].tolist()
            usable[i + 251 : end] = True
            label = "series_end" if k == len(spans) - 1 else "gap"
            yield from process(
                asset,
                "member",
                p.days,
                vals,
                regime,
                offset=i,
                member=inside[i:end],
                missing=label,
            )
        membership.append(
            dict(
                symbol=asset,
                issuer=rows.issuer.iloc[-1],
                sessions=int(in_period.sum()),
                quoted=int((valid & in_period).sum()),
                warm=int((in_period & usable).sum()),
                gaps=len(spans) - 1,
                first=days[in_period][0],
                last=days[in_period][-1],
            )
        )
    pd.DataFrame(membership).to_csv(OUT / "membership_coverage.csv", index=False)


def run():
    prices = series()
    regime = classify(prices["GSPC"])
    events = []
    watch = {}
    for symbol, p in prices.items():
        group = (
            "us"
            if symbol in USA
            else "overseas"
            if symbol in ABROAD
            else "index"
            if symbol in INDICES
            else "fred"
        )
        events.extend(process(symbol, group, p.index.tolist(), p.tolist(), regime))
        watch[symbol] = observe(p.to_dict(), p.index.tolist())
    (OUT / "watch.json").write_text(json.dumps(watch, sort_keys=True, indent=2) + "\n")
    events.extend(equity(regime))
    df = pd.DataFrame(events)
    assert len(df) % len(RULES) == 0
    assert not df.duplicated(["symbol", "onset", "rule"]).any()
    # Session distance is measured between signal closes. A shared exit/entry close is allowed.
    df["spaced"] = False
    for _, group in (
        df[df.day.notna()].sort_values("moment").groupby(["symbol", "rule"])
    ):
        previous = -1000
        for k, x in group["moment"].items():
            if x - previous >= 63:
                df.loc[k, "spaced"] = True
                previous = x
    df.to_csv(OUT / "events.csv.gz", index=False, float_format="%.12g")
    print(
        df.groupby(["pool", "rule"])
        .status63.value_counts()
        .unstack()
        .fillna(0)
        .astype(int)
    )
    return df


if __name__ == "__main__":
    run()
