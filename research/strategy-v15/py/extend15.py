"""Check every line ending on the historical tape boundary, without using subsequent returns."""

import hashlib

import numpy as np
import pandas as pd
from companies15 import V6
from months15 import V10, D
from prep10 import read, unadjusted
from replica15 import OUT
from transfer import prices_to_returns


def restore(p):
    original = np.load(V10 / "in/resolved.npz")
    days = original["dates"].tolist()
    assert days == p.days
    names = original["names"].tolist()
    h = days.index("2024-12-31")
    raw = original["close"]
    adj = original["adj"]
    notes = []
    for i, t in enumerate(names):
        if not raw[h, i] > 0 or np.any(raw[h + 1 :, i] > 0):
            continue
        j = p.bylabel[t]
        trace = dict(
            asset=t,
            anchored=False,
            reason="no same-name daily continuation",
            sessions=0,
        )
        notes.append(trace)
        if p.stock[h + 1 :, j].any():
            trace.update(reason="longer tape already present")
            continue
        f = next(
            (
                src / (t + ".csv.gz")
                for src in [V6 / "in/ya", V10 / "in/quotes", D / "quotes"]
                if (src / (t + ".csv.gz")).is_file()
            ),
            None,
        )
        if f is None:
            continue
        q = read(f)
        price = unadjusted(q, "ya").where(q.volume > 0).reindex(days).to_numpy()
        value = q.adj_close.where(q.volume > 0).reindex(days).to_numpy()
        before = slice(h - 59, h + 1)
        ratio = price[before] / raw[before, i]
        trace.update(sha256=hashlib.sha256(f.read_bytes()).hexdigest())
        if not (
            np.sum(np.abs(ratio - 1) < 0.005) >= 55
            and abs(ratio[-1] - 1) < 0.001
            and value[h] > 0
            and value[h + 1] > 0
        ):
            trace.update(reason="unconfirmed at boundary")
            continue
        attached = adj[:, i].copy()
        ok = (value > 0) & (price > 0)
        ok[: h + 1] = False
        attached[ok] = value[ok] * (adj[h, i] / value[h])
        changes, marks = prices_to_returns(attached[:, None])
        p.raw[ok, j] = price[ok]
        p.moves[h + 1 :, j] = changes[h + 1 :, 0]
        p.returns[h + 1 :, j] = marks[h + 1 :, 0]
        p.stock[ok, j] = True
        p.tradeable[ok, j] = True
        trace.update(
            anchored=True,
            reason="continuation anchored on last common close",
            sessions=int(ok.sum()),
        )
    report = pd.DataFrame(notes)
    report.to_csv(OUT / "filings" / "boundary.csv", index=False)
    return report
