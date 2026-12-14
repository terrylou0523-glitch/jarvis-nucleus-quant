"""Close-only monthly ranking kernel for the five registered families."""

import numpy as np
from config import GROWTH, SECTORS


def ranks(frame, g, variant):
    is_stock = g in "ABC"
    x = frame[frame.kind == ("stock" if is_stock else "etf")].copy()
    if g in "DE":
        x = x[x.asset.isin(SECTORS if g == "D" else GROWTH)]
    if g == "B":
        x = x.sort_values(["adv", "ticker"], ascending=[False, True]).head(50)
    if g == "C":
        x = x.dropna(subset=["breadth"] + (["accel"] if variant == 2 else []))
        if len(x) < 50:
            return []
    if g == "E" and variant == 2:
        x = x.dropna(subset=["r504", "r756"])
    x = x.set_index("asset")
    x = x.sort_values("ticker")
    if x.empty:
        return []
    assert x.index.is_unique
    cols = [
        "r63",
        "r126",
        "r252",
        "l126",
        "l252",
        "near",
        "vol",
        "adv",
        "r504",
        "r756",
        "breadth",
        "accel",
    ]
    z = x[cols].rank(method="average", pct=True)
    m = (z.r63 + z.r126 + z.r252) / 3
    l = (z.l126 + z.l252) / 2
    if g == "C":
        score = (
            (m + z.breadth) / 2 if variant == 1 else (2 * m + z.breadth + z.accel) / 4
        )
    elif variant == 1:
        score = m
    elif g in ("A", "D"):
        score = (2 * l + z.near + (-x.vol).rank(method="average", pct=True)) / 4
    elif g == "B":
        score = (2 * m + z.near + z.adv) / 4
    elif g == "E":
        score = (z.r252 + z.r504 + z.r756) / 3
    else:
        raise ValueError(g)
    # Deterministic alphabetical tie breaks after an equal-weight composite.
    return list(
        score.dropna().round(12).sort_values(ascending=False, kind="stable").index
    )


def choose(ranking, held, count):
    """Keep incumbents only within the ranking buffer, fill empty slots by rank."""
    kept = [t for t in ranking[: 2 * count] if t in held][:count]
    return kept + [t for t in ranking if t not in kept][: count - len(kept)]


def weights(guard, state, ranking, held, count):
    if not state[guard]:
        safe = state[guard + "_safe"]
        return {"SPY": 0.25, **({safe: 0.75} if safe else {})}
    return {t: 1 / count for t in choose(ranking, held, count)}


def market(spy, qqq, ief, gld):
    """SPY and IEF are trailing adjusted closes. QQQ is month-end only."""
    if len(spy) < 200 or len(qqq) < 10 or len(ief) < 127 or len(gld) < 127:
        raise ValueError("Insufficient market prices")
    if any(not np.all(np.isfinite(s)) or min(s) <= 0 for s in (spy, qqq, ief, gld)):
        raise ValueError("Invalid market prices")
    flag = None
    for j in range(len(spy), 199, -1):
        avg = np.mean(spy[j - 200 : j])
        if spy[j - 1] > avg * 1.01:
            flag = True
            break
        if spy[j - 1] <= avg * 0.99:
            flag = False
            break
    if flag is None:
        raise ValueError("Cannot establish buffered regime")
    gold = gld[-1] / gld[-127]
    bonds = ief[-1] / ief[-127]
    return {
        "J": bool(flag),
        "J_safe": "IEF" if ief[-1] > np.mean(ief[-100:]) else None,
        "T": bool(qqq[-1] > np.mean(qqq[-10:])),
        "T_safe": ("GLD" if gold >= bonds else "IEF") if max(gold, bonds) > 1 else None,
    }
