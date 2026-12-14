"""Build every month from the full, date-specific universe before applying the financial screens."""

import numpy as np
import pandas as pd
from control import CACHE, FEATURES, STYLES, mapping, sha
from tape import as_of, history, index_trail


def price_rows(ids, r, p, shares, cap_limit=1500):
    assert r.shape[0] == 252 and p.shape[0] == 20
    cap = np.abs(p[-1].astype(float)) * shares
    whole = np.flatnonzero(np.isfinite(cap) & (cap > 0))
    # The cap universe is defined before history or price screens are applied.
    order = whole[np.lexsort((ids[whole], -cap[whole]))[:cap_limit]]
    history_ok = np.isfinite(r[:, order])
    ok = (
        (p[-1, order] >= 5)
        & ((p[:, order] > 0).sum(axis=0) >= 18)
        & (history_ok.sum(axis=0) >= 240)
        & history_ok[-21:].all(axis=0)
    )
    keep = order[ok]
    daily = r[:, keep].astype(float)
    logs = np.log1p(np.nan_to_num(daily, nan=0.0))
    path = np.cumsum(logs, axis=0)
    relative = np.exp(path - path[-1])
    largest = np.partition(logs[-126:], -5, axis=0)[-5:]
    x = pd.DataFrame(index=pd.Index(ids[keep], name="id"))
    x["cap_rank"] = np.flatnonzero(ok) + 1
    for d in (63, 126, 252):
        x["m" + str(d)] = np.expm1(logs[-d:].sum(0))
    for d in (126, 252):
        x["l" + str(d)] = np.expm1(logs[-d:-21].sum(0))
    x["near"] = 1 / relative.max(axis=0)
    x["smooth"] = np.expm1(logs[-126:].sum(0) - np.maximum(largest, 0).sum(0))
    x["vol"] = np.nanstd(daily[-63:], axis=0, ddof=1)
    x["above"] = relative[-200:].mean(axis=0) < 1.0
    assert np.isfinite(x.to_numpy(dtype=float)).all() and x.index.is_unique
    return x.sort_index(), len(whole)


def composite(x):
    z = x.drop(columns=["above", "cap_rank"]).rank(pct=True, method="average")
    m = (z.m63 + z.m126 + z.m252) / 3
    l = (z.l126 + z.l252) / 2
    earnings = (z.EarningsSurprise + z.RevenueSurprise) / 2
    return {
        "M": m,
        "P": (l + z.near + z.smooth) / 3,
        "R": (2 * m + 2 * z.REV6 + z.near) / 5,
        "E": (2 * m + 2 * earnings + z.roaq) / 5,
        "F": (2 * m + z.REV6 + earnings + z.IndMom + z.DelBreadth) / 6,
    }


def score_month(base, items, styles):
    ranks = {}
    counts = {}
    for size in [500, 1500]:
        x = base.loc[base.cap_rank <= size].join(items, how="left").sort_index()
        if size == 500:
            ranks["safe"] = (
                x.vol.sort_values(kind="stable").head(12).index.astype(int).tolist()
            )
        scores = composite(x)
        for style in styles:
            s = scores[style].dropna()
            if style != "M":
                mask = (x.m126 > 0) & x.above
                s = s[mask.reindex(s.index)]
            key = style + str(size)
            counts[key] = len(s)
            ranks[key] = (
                [
                    int(a)
                    for a in s.round(12)
                    .sort_values(ascending=False, kind="stable")
                    .head(24)
                    .index
                ]
                if len(s) >= 50
                else []
            )
        counts["eligible_" + str(size)] = len(x)
    return ranks, counts


def signal(year, extra=0, retain=None):
    ds, ids, r, p, shares = history(year)
    g = index_trail("GSPC", ds)
    avg = pd.Series(g).rolling(200).mean().to_numpy()
    j = np.where(g > avg * 1.01, 1, np.where(g <= avg * 0.99, 0, np.nan))
    j = pd.Series(j).ffill().to_numpy()
    mo = ds.astype("datetime64[M]")
    days = np.flatnonzero(
        (mo[:-1] != mo[1:])
        & (ds[1:].astype("datetime64[Y]").astype(int) + 1970 == year)
    )
    assert len(days) == 12 and min(days) >= 252
    styles = "MP" if year < 1980 else STYLES
    output = []
    for i in days:
        d = str(ds[i])
        month = d[:7]
        x, n = price_rows(ids, r[i - 251 : i + 1], p[i - 19 : i + 1], shares[i])
        if year >= 1980:
            items, sources = as_of(month, extra)
        else:
            items = pd.DataFrame(index=x.index, columns=FEATURES, dtype=float)
            sources = [None, None]
        ranks, counts = score_month(x, items, styles)
        assert np.isfinite(j[i])
        output.append(
            {
                "signal": d,
                "trade": str(ds[i + 1]),
                "J": bool(j[i]),
                "above": float(x.above.mean()),
                "population": int(np.isfinite(p[i]).sum()),
                "capitalized": n,
                "counts": counts,
                "ranks": ranks,
                "reference": sources,
            }
        )
        if retain is not None:
            retain(d, x, items)
    return output


def build(first, last, extra=0):
    dest = CACHE / f"screen_{extra}"
    dest.mkdir(parents=True, exist_ok=True)
    manifest = {}
    for year in range(first, last + 1):
        path = dest / f"{year}.json"
        rows = signal(year, extra)
        mapping(path, rows)
        manifest[str(year)] = sha(path)
        print(year, rows[0]["counts"], flush=True)
    return manifest


if __name__ == "__main__":
    import sys

    build(*(int(a) for a in sys.argv[1:]))
