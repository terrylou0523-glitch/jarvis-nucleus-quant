"""Overlay actual company terms on the frozen ledger without changing any orders.

No portfolio owns the successor before the trigger. Withholding, taxes, and an
economic cost of late settlement beyond the original lock are not modeled.
"""

from copy import copy
from pathlib import Path

import numpy as np
import pandas as pd
from evaluate import tag
from ledger import run

HERE = Path(__file__).parent


def register():
    df = pd.read_csv(
        HERE / "register.csv",
        dtype={"security": str, "asset": str, "second_asset": str},
    )
    assert df.security.is_unique and df.security.str.fullmatch("[0-9a-f]{12}").all()
    assert (df.gross_recovery.notna() == df.evidence.eq("filings")).all()
    ok = df[df.evidence == "filings"]
    assert (ok.gross_recovery >= 0).all() and (ok.evidence_by >= ok.last_session).all()
    assert (ok.evidence_by < ok.release).all() and (
        ok.quote_by.dropna() < ok.loc[ok.quote_by.notna(), "release"]
    ).all()
    assert ((ok.ratio > 0) == ok.quote_by.notna()).all()
    assert (ok.loc[ok.quote_by.notna(), "last_session"] < ok.quote_by.dropna()).all()
    return {r.security: r for r in df.itertuples()}


def mult(note, day, fallback, mode):
    # Only documents that existed before the release may affect NAV.
    if (
        note is None
        or note.evidence != "filings"
        or note.evidence_by >= day
        or (isinstance(note.quote_by, str) and note.quote_by >= day)
    ):
        return fallback, "unverified"
    if mode == "cash" and note.basis != "cash_or_selected_cash":
        return fallback, "no_equity_marks"
    if mode == "issuer_haircut" and note.ratio:
        return note.gross_recovery * 0.9, "ten_pct_equity_deal_cut"
    if mode == "academic" and note.academic_match:
        return note.implied_recovery, "implied_check_only"
    return note.gross_recovery, "filings"


class Posted:
    """Keep all tape cells intact except for positions already due for release."""

    def __init__(self, values, postings):
        self.raw = values
        self.postings = postings

    def __getitem__(self, key):
        r = self.raw[key]
        if key not in self.postings:
            return r
        v = self.postings[key]
        return (1 + (float(r) if np.isfinite(r) else 0.0)) * v - 1


def due(history):
    return [(d, t) for d, t, event, _ in history.exceptions if event == "terminal_loss"]


def adjusted(
    p,
    c,
    first,
    last,
    cost,
    regs,
    *,
    fallback=0.7,
    mode="filings",
    prototype=None,
    **options,
):
    """Use the loss run only for dates of extinguished positions, never for rankings."""
    assert 0 <= fallback <= 1
    if prototype is None:
        prototype = run(p, c, first, last, cost, detail=True, **options)
    positions = due(prototype)
    idx = {p.days[i]: i for i in range(prototype.lo, prototype.hi)}
    postings = {}
    log = []
    for day, t in positions:
        item = tag(t)
        value, source = mult(regs.get(item), day, fallback, mode)
        i, j = idx[day], p.lookup[t]
        assert not p.tradeable[i, j] and (i, j) not in postings
        assert np.isfinite(value) and value >= 0
        postings[i, j] = value * (1 - cost / 1e4)
        log.append(
            {
                "day": day,
                "security": item,
                "source": source,
                "gross": value,
                "net": postings[i, j],
            }
        )
    q = copy(p)
    q.returns = Posted(p.returns, postings)
    # The existing lock releases 100% of the re-marked value on the same day.
    r = run(q, c, first, last, cost, detail=True, haircut=0, **options)
    assert due(r) == positions
    assert r.schedule == prototype.schedule
    return r, log


def dates_of_drawdown(p, r):
    path = np.r_[1.0, np.column_stack((r.before, r.nav)).ravel()]
    bottom = int(np.argmax(1 - path / np.maximum.accumulate(path)))
    high = int(np.argmax(path[: bottom + 1]))
    after = np.flatnonzero(path[bottom:] >= path[high])

    def date(k):
        return p.days[r.lo + max(0, (k - 1) // 2)]

    return {
        "peak": date(high),
        "bottom": date(bottom),
        "recovered": date(bottom + after[0]) if len(after) else "",
    }
