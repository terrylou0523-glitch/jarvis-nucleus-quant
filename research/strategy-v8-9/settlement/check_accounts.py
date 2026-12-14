"""Secondary ledger: share units, independently reconstructed decisions and bracketed costs."""

import numpy as np
from control import universe
from evaluate import tag
from scipy.optimize import brentq


def audit(p, name, first, last, cost, original, registry, unresolved=0.7):
    spec = universe(p.version)[2][name]
    lo = int(p.ypos[first][0])
    hi = int(p.ypos[last][-1]) + 1
    available = 1.0
    pool = {}
    level = {}
    stale = {}
    pending = set()
    peak_error = 0.0
    max_pre = 0.0
    turn_error = 0.0
    redemptions = 0
    charges = 0.0
    trades = 0
    regime = None
    slate = []
    target_days = set()
    for offset, h in enumerate(range(lo, hi)):
        row = p.signals.get(h)
        new = None
        if p.version == 9:
            growth = bool(p.guards[spec.guard][h])
        elif row:
            growth = spec.guard == "N" or row[spec.guard]
        else:
            growth = regime
        if row:
            ranking = row["ranks"][spec.style + str(spec.scope)]
            retained = sorted(
                (t for t in pool if t in ranking[: 2 * spec.count]), key=ranking.index
            )
            if p.version == 8 and not regime:
                retained = []
            slate = list(dict.fromkeys(retained + ranking))[: spec.count]
            assert row["signal"] < p.days[h]
        if row or regime != growth:
            if p.version == 8 and not growth:
                new = dict.fromkeys(row["ranks"]["safe"], 0.25 / 12)
            else:
                new = dict.fromkeys(slate, (1.0 if growth else 0.25) / spec.count)
            regime = growth
            target_days.add(h)
            assert original.schedule[h] == (new, growth)
        assert regime == original.bull[offset]
        if offset:
            available *= 1 + p.bills[h]
            for t in list(pool):
                r = p.returns[h, t]
                if np.isfinite(r):
                    level[t] *= 1 + float(r)
                if p.tradeable[h, t]:
                    stale.pop(t, None)
                else:
                    since = stale.setdefault(t, h)
                    if h - since >= 19 or h == hi - 1:
                        ent = registry.get(tag(p.ids[t]))
                        use = unresolved
                        if (
                            ent is not None
                            and ent.evidence == "filings"
                            and p.days[h] > ent.evidence_by
                            and (ent.ratio == 0 or p.days[h] > ent.quote_by)
                        ):
                            use = ent.gross_recovery
                        proceeds = pool[t] * level[t] * use
                        charges += proceeds * cost / 10000
                        redemptions += 1
                        available += proceeds - proceeds * cost / 10000
                        del pool[t], level[t], stale[t]
                        pending.discard(t)
        old = {t: n * level[t] for t, n in pool.items()}
        before = available + sum(old.values())
        max_pre = max(max_pre, abs(before - original.before[offset]))
        gross = 0.0
        if new is not None:
            trades += 1
            book = {t: v for t, v in old.items() if t not in stale}
            budget = sum(book.values()) + available
            w = {t: q for t, q in new.items() if p.tradeable[h, t]}
            securities = sorted(book.keys() | w.keys())

            def traded(nav, w=w, book=book, securities=securities):
                return sum(abs(w.get(t, 0) * nav - book.get(t, 0)) for t in securities)

            def balance(nav, budget=budget, traded=traded):
                return nav + traded(nav) * cost / 1.0e4 - budget

            if budget:
                net = brentq(balance, 0.0, budget, xtol=1.0e-15, rtol=1.0e-14)
            else:
                net = 0.0
            gross = traded(net)
            available = net * (1 - sum(w.values()))
            for t in book.keys() - w.keys():
                del pool[t], level[t]
            for t, weight in w.items():
                level.setdefault(t, 1.0)
                pool[t] = weight * net / level[t]
            pending = set(stale) - new.keys()
        else:
            for t in pending - stale.keys():
                gross += old[t]
                del pool[t], level[t]
            available += gross * (1 - cost / 1.0e4)
            pending.intersection_update(stale.keys())
        nav = available + sum(n * level[t] for t, n in pool.items())
        diff = abs(nav - original.nav[offset])
        peak_error = max(peak_error, diff)
        turn_error = max(turn_error, abs(gross / before - original.traded[offset]))
        assert np.isclose(nav, original.nav[offset], rtol=1e-8, atol=1e-9), (
            name,
            p.days[h],
            nav,
            original.nav[offset],
        )
        assert abs(gross * cost / 1e4 - original.fee[offset]) < 1.0e-8 * max(1, nav)
    assert target_days == original.schedule.keys()
    assert (
        max(peak_error, max_pre) < 1.0e-7 * max(1, original.nav.max())
        and turn_error < 1.0e-6
    )
    return {
        "code": name,
        "bps": cost,
        "start": first,
        "end": last,
        "days": hi - lo,
        "instructions": trades,
        "redemptions": redemptions,
        "redemption_dollars_charged": charges,
        "maximum_nav_error": peak_error,
        "maximum_pre_error": max_pre,
        "maximum_turnover_error": turn_error,
    }
