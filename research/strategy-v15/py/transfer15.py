"""Unchanged implementation of the live P10 score on dated alternative investable lists."""

import hashlib
import json
import os
from pathlib import Path

import numpy as np
import pandas as pd
from app.p10 import rank, targets
from evaluate11 import save
from events13 import NPORT, PAST, SAME, SP, V10, foundation
from exits import simulate
from orders14 import register
from prep10 import read, unadjusted
from quotes11 import NDX, V6
from replica15 import OUT, V14, D, score
from trade13 import docs
from transfer import eligible_members, prices_to_returns

V11 = Path(os.getenv("V11_HOME", V14.parent / "strategy-v11")).resolve()
RANGES = {
    PAST: {"linked": (2005, 2019)},
    SP: {
        "linked": (2012, 2026),
        "early": (2012, 2019),
        "late": (2020, 2026),
        "recent": (2025, 2026),
    },
    NPORT: {"linked": (2020, 2026), "recent": (2025, 2026)},
    NDX: {"linked": (2020, 2026), "recent": (2025, 2026)},
}
RANGES["filings"] = {
    "linked": (2022, 2026),
    "overlap": (2022, 2024),
    "recent": (2025, 2026),
}
REF = {"filings": "VTI", PAST: "VTI", SP: "SPY", NPORT: "VTI", NDX: "QQQ"}


def extend_ndx(p):
    roster = pd.read_csv(V11 / "out/nasdaq_members.csv")
    base = np.load(V10 / "in/resolved.npz")
    adj = base["adj"]
    adj[(p.dates > np.datetime64("2017-08-25")), p.bylabel["WFM"]] = np.nan
    names = p.labels[:-1]
    for name in sorted(set(roster.asset) - set(names) | {"CCEP"}):
        q = read(V6 / "in/ya" / (name + ".csv.gz"))
        s = unadjusted(q, "ya").reindex(p.days).to_numpy()
        v = q.adj_close.where(q.volume > 0).reindex(p.days).to_numpy()
        if name == "CCEP":
            j = names.index(name)
            adj[:, j] = v
            p.raw[:, j] = s
        else:
            names.append(name)
            adj = np.column_stack([adj, v])
            p.raw = np.column_stack([p.raw, s])
    p.labels = names + ["SPY"]
    p.spy = len(names)
    p.bylabel = {s: j for j, s in enumerate(names)}
    p.moves, marks = prices_to_returns(adj)
    p.returns = np.column_stack([marks, p.returns[:, -1]])
    p.stock = (adj > 0) & (p.raw > 0)
    p.tradeable = np.column_stack([p.stock, p.tradeable[:, -1]])
    return roster


def prepare(key):
    p = foundation(key)
    roster = extend_ndx(p) if key == NDX else None
    p.signals = {}
    obs = []
    for h in p.month_first:
        if p.years[h] < RANGES[key]["linked"][0]:
            continue
        d = p.days[h - 1]
        if key == NDX:
            active = roster[(roster.start <= d) & (roster.end > d)]
            asof = pub = ""
            assert 100 <= len(active) <= 104
        else:
            active, asof, pub = eligible_members(
                d, p.sp, p.book, SP if key == SP else NPORT
            )
        assert not pub or pub < d
        symbols = active.asset.tolist()
        ix = [p.bylabel[s] for s in symbols]
        assert len(ix) == len(set(ix))
        when = int(d.replace("-", ""))
        g = p.groups[(p.groups.start <= when) & (p.groups.finish >= when)].sort_values(
            ["asset", "start", "company"]
        )
        aliases = dict(zip(g.asset, g.company))
        value = score(p.moves[h - 252 : h], p.raw[h - 20 : h], ix)
        rows = []
        for j in ix:
            if value[j] is None:
                continue
            label = p.labels[j]
            group = SAME.get(label, label)
            rows.append((label, aliases.get(group, group), value[j]))
        ordered = rank(rows)
        p.signals[int(h)] = dict(
            signal=d,
            trade=p.days[h],
            bull=bool(p.guard[h]),
            monthly=True,
            P=[p.bylabel[t] for t in ordered[:40]],
        )
        obs.append(
            dict(
                signal=d,
                trade=p.days[h],
                bull=bool(p.guard[h]),
                asof=asof,
                public=pub,
                scope=len(ix),
                quoted=int(p.stock[h - 1, ix].sum()),
                eligible=len(rows),
                companies=len(ordered),
                digest=hashlib.sha256(json.dumps(ordered[:40]).encode()).hexdigest(),
            )
        )
    output = OUT / key
    output.mkdir(exist_ok=True)
    save(pd.DataFrame(obs), output / "coverage.csv")
    (D / (key + ".json")).write_text(json.dumps(list(p.signals.values())))
    return p


def panel(key):
    if key == "filings":
        from bridge15 import panel as proxy

        return proxy()
    p = foundation(key)
    if key == NDX:
        extend_ndx(p)
    p.signals = {
        p.days.index(s["trade"]): s
        for s in json.loads((D / (key + ".json")).read_text())
    }
    return p


def decide(p, h, settings, book, bull):
    row = p.signals.get(h)
    if row is None:
        return None
    nxt = row["bull"]
    desired = targets(nxt, row["P"], book, bull, spy=p.spy)
    if nxt == bull and set(desired) == set(book):
        return None
    return ("month", nxt, desired, tuple(desired) if nxt else ())


def trade(p, a, b, cost, reg, **kw):
    return simulate(p, None, a, b, cost, reg, decide_order=decide, **kw)


def evidence(k):
    reg = register() if k not in RANGES or k == PAST else docs(k)
    path = D.parent / "additional.csv"
    if path.exists():
        for r in pd.read_csv(path).itertuples():
            reg[r.asset, r.last_session] = r
    return reg


def claims(p, k, periods):
    reg = evidence(k)
    result = []
    for test, (beg, end) in periods.items():
        f, s = trade(p, beg, end, 25, reg)
        for i, w in enumerate(
            (s, trade(p, beg, end, 25, reg, fixed=s.orders, delay=1)[1])
        ):
            for a in w.receipts:
                result.append(dict(scope=k, period=test, lag=i, **a))
    if result:
        z = pd.DataFrame(result)
        save(z, OUT / k / "claims.csv")
        print(k, "claims", len(z), "unknown", z[~z.verified].asset.unique(), flush=True)
    else:
        print(k, "no claims", flush=True)


if __name__ == "__main__":
    for k, periods in RANGES.items():
        if k != "filings":
            p = prepare(k)
        else:
            p = panel(k)
        claims(p, k, periods)
