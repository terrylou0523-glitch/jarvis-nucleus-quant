"""Same decisions and fill delay in two different strictly dated rosters."""

import hashlib
import json

import numpy as np
import pandas as pd
from evaluate import tag
from history10 import evaluate
from ledger import run
from market import switches
from patch10 import issuers
from payout import due
from prep10 import DATA, HERE
from screen import price_rows
from sleeves import CODE

NPORT = "vanguard"
SP = "sp500"
YEAR = {SP: 2012, NPORT: 2020}


def release(book, d):
    dates = book.loc[book.public < d, "public"]
    if dates.empty:
        raise ValueError("No prior public filing")
    m = book[book.public == dates.max()]
    if (
        not len(m) == 500
        or not m.asset.is_unique
        or m.qd.nunique() != 1
        or m.dt.max() >= dates.max()
    ):
        raise ValueError("Invalid roster")
    return m


def ranks(returns, raw, labels, symbols):
    # Reuse the original 240/252, 21/21, 18/20 tests and include every listed
    # name before filtering, not a current-members or survivors-only replacement.
    count = len(labels)
    ids = np.arange(count, dtype=np.int64)
    value = np.ones(count)
    shares = np.divide(1.0, raw[-1], out=value, where=raw[-1] > 0)
    x, _ = price_rows(ids, returns, raw, shares, cap_limit=count)
    ticker = np.asarray(symbols)
    if len(x) < 50:
        raise ValueError("insufficient history")
    z = x[["m63", "m126", "m252"]].rank(method="average", pct=True)
    m = z.mean(axis=1).round(12)
    order = m.sort_values(kind="stable", ascending=False).index[:24]
    safe = x.vol.sort_values(kind="stable").index[:12]
    view = pd.concat([m.rename("score"), x[["m63", "m126", "m252", "vol"]]], axis=1)
    view["symbol"] = ticker[view.index]
    view["asset"] = np.asarray(labels)[view.index]
    assert len(order) == 24 and len(safe) == 12
    return {"M500": order.tolist(), "safe": safe.tolist()}, view


def eligible_members(d, sp, book, universe):
    if universe == SP:
        x = sp[(sp.start <= d) & (sp.end > d)]
        assert 490 <= len(x) <= 510 and x.asset.is_unique and x.ticker.is_unique
        return x[["asset", "ticker"]].copy(), "", ""
    x = release(book, d)
    return (
        x[["asset", "t"]].rename(columns={"t": "ticker"}),
        x.qd.iat[0],
        x.public.iat[0],
    )


def prices_to_returns(adj):
    out = np.full_like(adj, np.nan)
    out[1:] = adj[1:] / adj[:-1] - 1
    carries = pd.DataFrame(adj).ffill().shift(1).to_numpy()
    marks = adj / carries - 1
    return out, marks


def decisions(p, universe, values, adj, quality, raw, tape, record=True):
    sp = issuers(pd.read_csv(DATA / "membership.csv"))
    book = pd.read_csv(DATA / "matched.csv")
    filings = pd.read_csv(HERE / "out/reports.csv")
    book["public"] = book.qd.map(filings.set_index("asof").public)
    assert book.public.notna().all() and book.test.all() and len(book) == 14500
    index = tape["GSPC"]
    trigger = switches(index)[0]
    avg = pd.Series(index).rolling(200).mean().to_numpy()
    col = {v: j for j, v in enumerate(p.labels)}
    stats = []
    reasons = []
    final = None
    for i in p.begins:
        if p.years[i] < YEAR[universe]:
            continue
        d = p.days[i - 1]
        roster, asof, public = eligible_members(d, sp, book, universe)
        roster = roster.sort_values(["ticker", "asset"], ignore_index=True)
        labels = roster.asset.to_list()
        tickers = roster.ticker.to_list()
        j = np.array([col[t] for t in labels])
        ret = values[i - 252 : i, j]
        actual = raw[i - 20 : i, j]
        local, details = ranks(ret, actual, labels, tickers)
        mapped = {k: j[ordered].tolist() for k, ordered in local.items()}
        row = {
            "trade": p.days[i],
            "signal": d,
            "J": bool(trigger[i - 1]),
            "ranks": mapped,
        }
        p.signals[int(i)] = row
        p.index_at[int(i)] = (float(index[i - 1]), float(avg[i - 1]))
        n = np.isfinite(ret)
        history = n.sum(axis=0)
        reasons_for = np.select(
            [
                ~np.isfinite(actual[-1]),
                actual[-1] < 5,
                history < 240,
                ~n[-21:].all(0),
                (actual > 0).sum(0) < 18,
            ],
            ["no_quote", "under_5", "warmup", "gap_21", "gap_20"],
            "ok",
        )
        assert (reasons_for == "ok").sum() == len(details)
        for t in np.flatnonzero(reasons_for != "ok"):
            reasons.append([d, labels[t], reasons_for[t], history[t]])
        stats.append(
            {
                "signal": d,
                "trade": p.days[i],
                "as_of": asof,
                "public": public,
                "bull": bool(trigger[i - 1]),
                "screened": len(labels),
                "quoted": int(np.isfinite(actual[-1]).sum()),
                "no_quote": int((reasons_for == "no_quote").sum()),
                "low": int((reasons_for == "under_5").sum()),
                "warmup": int((reasons_for == "warmup").sum()),
                "gap": int(np.char.startswith(reasons_for, "gap").sum()),
                "eligible": len(details),
                "source_proxy": int((quality[i - 1, j] == 3).sum()),
                "digest": hashlib.sha256(
                    json.dumps(
                        {k: [labels[jj] for jj in ix] for k, ix in local.items()},
                        sort_keys=True,
                    ).encode()
                ).hexdigest(),
            }
        )
        assert row["signal"] < row["trade"] and len(set(mapped["M500"])) == 24
        final = details.copy()
        for name, ids in local.items():
            final[name] = pd.Series(range(1, len(ids) + 1), index=ids, dtype="Int64")
    assert len(stats) == 12 * (2027 - YEAR[universe])
    if record:
        out = HERE / "out" / universe
        out.mkdir(exist_ok=True, parents=True)
        pd.DataFrame(stats).to_csv(out / "coverage.csv", index=False)
        pd.DataFrame(reasons, columns=["signal", "asset", "status", "days"]).to_csv(
            out / "screen_gaps.csv", index=False
        )
        final[final.M500.notna() | final.safe.notna()].sort_values(
            ["M500", "safe"]
        ).to_csv(out / "last_scores.csv", index=False, float_format="%.10g")
    p.last = final


class Panel:
    version = 8
    incomplete = True

    def __init__(self, universe, record=True, limited=False):
        tape = np.load(DATA / ("limited.npz" if limited else "resolved.npz"))
        self.labels = tape["names"].tolist()
        self.ids = 300000 + np.arange(len(self.labels))
        self.lookup = {int(i): j for j, i in enumerate(self.ids)}
        self.translate = {tag(i): s for i, s in zip(self.ids, self.labels, strict=True)}
        self.days = tape["dates"].tolist()
        self.dates = np.array(self.days, dtype="datetime64[D]")
        self.years = self.dates.astype("datetime64[Y]").astype(int) + 1970
        self.months = self.dates.astype("datetime64[M]").astype(int)
        self.begins = np.flatnonzero(np.r_[True, np.diff(self.months) > 0])
        self.ends = np.r_[self.begins[1:] - 1, len(self.days) - 1]
        self.ypos = {
            int(y): np.flatnonzero(self.years == y) for y in np.unique(self.years)
        }
        self.bills = tape["bills"]
        adj = tape["adj"]
        self.prices = tape["close"]
        self.tradeable = (adj > 0) & (self.prices > 0)
        values, self.returns = prices_to_returns(adj)
        self.signals = {}
        self.index_at = {}
        self.universe = universe
        self.bench = {k: tape[k] for k in ["SPY", "QQQ", "VTI"]}
        decisions(
            self, universe, values, adj, tape["quality"], self.prices, tape, record
        )

    def baseline(self, k, first, last):
        a = self.bench[k][self.ypos[first][0] : self.ypos[last][-1] + 1]
        assert np.all(a > 0)
        return np.r_[0.0, a[1:] / a[:-1] - 1]


def incident(p):
    z = HERE / "out" / p.universe
    found = []
    moves = []
    skips = []
    first = YEAR[p.universe]
    for delay in (0, 1):
        r = run(p, CODE, first, 2026, 25, detail=True, delay=delay)
        for d, t in due(r):
            h = p.days.index(d)
            j = p.lookup[t]
            prev = p.days[np.flatnonzero(p.tradeable[:h, j])[-1]]
            found.append(
                {"day": d, "asset": p.labels[j], "last": prev, "sleeve": delay + 1}
            )
        for d, t, e, val in r.exceptions:
            if e in ("locked", "unfilled"):
                skips.append((d, p.labels[p.lookup[t]], e, delay + 1))
        for k, line in enumerate(r.ledger):
            left = p.days.index(line[1]) + 1
            right = (
                p.days.index(r.ledger[k + 1][1]) + 1
                if k + 1 < len(r.ledger)
                else len(p.days)
            )
            for j in line[5]:
                for h in left + np.flatnonzero(abs(p.returns[left:right, j]) > 0.25):
                    moves.append((p.days[h], p.labels[j], p.returns[h, j]))
    pd.DataFrame(found, columns=["day", "asset", "last", "sleeve"]).to_csv(
        z / "due.csv", index=False
    )
    pd.DataFrame(skips, columns=["day", "asset", "reason", "sleeve"]).to_csv(
        z / "skips.csv", index=False
    )
    pd.DataFrame(moves, columns=["day", "asset", "ret"]).drop_duplicates().sort_values(
        "day"
    ).to_csv(z / "moves.csv", index=False)
    print(
        p.universe,
        "due",
        sorted({r["asset"] for r in found}),
        "moves",
        len(set(moves)),
        flush=True,
    )


def registered(p):
    notes = {}
    proof = pd.read_csv(HERE / "terms.csv")
    for r in proof.itertuples():
        j = p.labels.index(r.asset)
        t = p.days.index(r.day)
        last = np.flatnonzero(p.tradeable[:t, j])[-1]
        assert p.days[last] == r.last_session
        assert r.last_session <= r.evidence_by < r.day
        if r.ratio > 0:
            assert r.last_session < r.quote_by < r.day
        assert not p.tradeable[last + 1 : t + 1, j].any()
        assert 0 <= r.gross_recovery < 3
        notes[tag(p.ids[j])] = r
    return notes


def run_transfer(p):
    first = YEAR[p.universe]
    refs = ["SPY", "VTI", "QQQ"]
    market = "VTI" if p.universe == NPORT else "SPY"
    regs = registered(p)
    for a, part in [(first, "linked"), (2025, "recent")]:
        data = evaluate(p, a, 2026, part, p.universe, regs, 0.70, market, refs)
        if data.unknown.max() > 0:
            for v, key in [(0.0, "lost"), (1.0, "flat")]:
                evaluate(
                    p,
                    a,
                    2026,
                    part + "_" + key,
                    p.universe,
                    regs,
                    v,
                    market,
                    refs,
                    pre=True,
                )


if __name__ == "__main__":
    import sys

    for u in (SP, NPORT):
        p = Panel(u)
        incident(p)
        if "--settled" in sys.argv:
            run_transfer(p)
