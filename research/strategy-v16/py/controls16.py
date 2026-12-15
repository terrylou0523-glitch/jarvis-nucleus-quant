"""Post-protocol controls. These figures cannot be used for rule selection."""

import numpy as np
import pandas as pd
from app.reversal import episodes
from bottom16 import assess, process
from source16 import ABROAD, FRED, HOLDOUT, USA, control, load
from summary16 import SEED, measure, pair, resample, summer, table


def close_test(sym, group, p):
    """Same onset, four clocks. Labels near_low and true_gap are strictly ex post."""
    v = p.tolist()
    days = p.index.tolist()
    for ev in episodes(v)[0]:
        a = ev.start
        end = min(a + 15, len(v) - 1)
        floor = min(range(a, end + 1), key=lambda h: (v[h], -h))
        for rule in ("dip", "bounce", "wait15", "confirm"):
            mark = (a + 15, floor) if rule == "wait15" else ev.marks.get(rule)
            row = dict(symbol=sym, group=group, onset=days[a], rule=rule)
            if mark is None or mark[0] + 64 >= len(v):
                row.update(
                    status="no_signal"
                    if not mark and ev.end is not None
                    else "incomplete"
                )
            else:
                i, low = mark
                row.update(day=days[i], status="done", delay=i - a)
                row.update(assess(v, days, i, low, 63, a, 0, "gap"))
                trough = min(v[a : i + 64])
                gap = v[i + 1] / trough - 1.0
                row.update(
                    true_gap=gap,
                    near_low=int(gap <= 0.03),
                    cost_of_wait=v[i + 1] / v[a + 1] - 1,
                    entry_cushion=1 - v[low] / v[i + 1],
                )
            yield row


def tables(d, label):
    rows = []
    full = []
    keys = ["symbol", "onset"]
    c = d[(d.rule == "confirm") & (d.status == "done")].set_index(keys)
    for method in ("dip", "wait15", "bounce"):
        alt = d[(d.rule == method) & (d.status == "done")].set_index(keys)
        common = c.index.intersection(alt.index)
        e = dict(
            group=label,
            alternative=method,
            n=len(common),
            all=len(d[d.rule == "dip"]),
            concluded=len(c),
            years=common.get_level_values(1).str[:4].nunique(),
        )
        for k in (
            "held63",
            "joint63",
            "return63",
            "mae63",
            "adverse1063",
            "true_gap",
            "near_low",
            "common63",
            "delay",
            "cost_of_wait",
            "entry_cushion",
        ):
            x = c.loc[common, k]
            b = alt.loc[common, k]
            e[k] = x.mean()
            e["other_" + k] = b.mean()
            e["change_" + k] = (x - b).mean()
        rows.append(e)
    for method in ("dip", "wait15", "bounce", "confirm"):
        z = d[(d.rule == method) & (d.status == "done")]
        full.append(
            dict(
                group=label,
                rule=method,
                n=len(z),
                joint=z.joint63.mean(),
                near_low=z.near_low.mean(),
                median_over_low=z.true_gap.median(),
                loss10=z.adverse1063.mean(),
                median_cost=z.cost_of_wait.median(),
                avg_net=z.return63.mean(),
            )
        )
    return rows, full


def comparison():
    data = []
    for sym in FRED:
        p = load(sym)[0]
        r = control(sym)[0]
        common = p.index.intersection(r.index)
        a = p.loc[common]
        b = r.loc[common]

        def signals(x):
            days = x.index.tolist()
            events = episodes(x.tolist())[0]
            stamps = {
                (
                    days[e.start],
                    days[e.marks["confirm"][0]],
                    days[e.marks["confirm"][1]],
                )
                for e in events
                if "confirm" in e.marks
            }
            return stamps

        x, y = signals(a), signals(b)
        data.append(
            dict(
                symbol=sym,
                start=common[0],
                end=common[-1],
                days=len(common),
                first=len(x),
                reference=len(y),
                same=len(x & y),
                only_first=str(sorted(x - y)),
                only_reference=str(sorted(y - x)),
            )
        )
    table(data, "check_index_signals")


def main():
    extra = []
    rows = []
    manifest = []
    for g, names in [("us", USA), ("overseas", ABROAD), ("additional", HOLDOUT)]:
        for s in names:
            series, meta = load(s)
            rows.extend(close_test(s, g, series))
            if g == "additional":
                manifest.append(meta)
                extra.extend(process(s, g, series.index.tolist(), series.tolist(), {}))
    table(manifest, "extra_prices")
    table(rows, "entry_clocks")
    d = pd.DataFrame(rows)
    paired = []
    full = []
    for key in ["us", "overseas", "additional", *USA, *ABROAD, *HOLDOUT]:
        p, f = tables(d[(d.group == key) | (d.symbol == key)], key)
        paired.extend(p)
        full.extend(f)
    table(paired, "entry_clocks_matched")
    table(full, "entry_clocks_all")
    e = pd.DataFrame(extra)
    table(extra, "extra_events")
    more = []
    ci = []
    summary = []
    rng = np.random.default_rng(SEED)
    for g in ["additional", *HOLDOUT]:
        u = e if g == "additional" else e[e.symbol == g]
        u = u.copy()
        u["spaced"] = False
        for name in u.rule.unique():
            t = u[u.rule == name]
            summary.append(dict(group=g, rule=name, **summer(t, 63, 25)))
            if name == "dip":
                continue
            x = pair(t, u[u.rule == "dip"], 63)
            more.append(measure(g, name, x, 63))
            if name == "confirm":
                ci.extend(resample(g, x, rng))
    table(more, "extra_pairs")
    table(ci, "extra_blocks")
    table(summary, "extra_grid")
    comparison()
    print(
        pd.DataFrame(paired)
        .iloc[:9][
            [
                "group",
                "alternative",
                "n",
                "held63",
                "other_held63",
                "near_low",
                "other_near_low",
                "joint63",
                "other_joint63",
                "change_return63",
                "change_common63",
            ]
        ]
        .round(4)
        .to_string(index=False)
    )


if __name__ == "__main__":
    main()
