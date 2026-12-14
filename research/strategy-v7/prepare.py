"""Build the earlier price history. Uses only the V6 raw files and explicitly dated links."""

import hashlib

import numpy as np
import pandas as pd
from config import DATA, OUT
from identities import DUAL, RENAME, membership
from panel import Prices
from prices import read_price
from rules import market, ranks

BEGIN = "2005-12-30"
END = "2011-12-30"
FUNDS = ["SPY", "QQQ", "IEF", "GLD"]
# Avoid carrying the price of a later user of a symbol into the earlier index.
# Use an explicit allow-list for those that leave the index before Nov 2011.
AVAILABLE = set(
    [
        "ACAS",
        "AMCC",
        "ASH",
        "BC",
        "CAR",
        "CTB",
        "CVG",
        "DDR",
        "DDS",
        "DYN",
        "FMCC",
        "FNMA",
        "IAC",
        "ITT",
        "JNY",
        "KBH",
        "LPX",
        "MBI",
        "MDP",
        "MTG",
        "MTW",
        "NAV",
        "NCR",
        "NYT",
        "ODP",
        "PMCS",
        "QLGC",
        "SANM",
        "SNV",
        "SSP",
        "STR",
        "TEX",
        "UIS",
        "MXIM",
        "CBE",
        "COV",
        "IR",
        "NE",
        "TEL",
    ]
)
AMBIGUOUS = {"LSI", "JCI", "PLD"}
HIST = {"BKR": ("BHI", "old18"), "TT": ("IR", "old18")}


def earlier():
    base = membership()
    x = pd.read_csv(DATA / "membership.csv", dtype=str).fillna(
        {"end_date": "2100-01-01"}
    )
    old = x[
        (x.start_date <= END) & (x.end_date > BEGIN) & (x.end_date <= "2011-11-01")
    ].copy()
    old = old.rename(columns={"start_date": "start", "end_date": "end"})
    old["asset"] = old.ticker.map(
        lambda t: (
            ("TT" if t == "IR" else RENAME.get(t, t)) if t in AVAILABLE else "OLD_" + t
        )
    )
    old["issuer"] = old.asset.map(lambda t: DUAL.get(t, t))
    x = pd.concat(
        [base[(base.start <= END) & (base.end > BEGIN)], old], ignore_index=True
    )
    x = x[(x.start <= "2011-11-30") & (x.end > BEGIN)].copy()
    x["kind"] = "stock"
    return (
        x.rename(columns={"start": "since"})
        .sort_values(["ticker", "since"])
        .reset_index(drop=True)
    )


def build(basefile):
    m = earlier()
    u = m.groupby("asset").agg(since=("since", "min"), end=("end", "max"))
    with np.load(basefile, allow_pickle=False) as q:
        cal = q["dates"]
        i = np.searchsorted(cal, END, side="right")
        cal = cal[:i]
        assert cal[-1] == END
        ix = pd.Index(cal)
        names = FUNDS + sorted(u.index)
        v = np.full((i, len(names), 3), np.nan)
        src = np.zeros(v.shape[:2], dtype=np.uint8)
        orig = q["names"].tolist()
        a = q["values"][:i]
        s = q["source"][:i]
        bills = q["bills"][:i]
        files = []
        for j, t in enumerate(names):
            if t in AMBIGUOUS:
                continue
            if t in orig:
                k = orig.index(t)
                v[:, j] = a[:, k]
                src[:, j] = s[:, k]
                continue
            if t.startswith("OLD_"):
                continue
            start, end = u.loc[t]
            paths = (
                [HIST[t]]
                if t in HIST
                else [(t, p) for p in ("old18", "ya", "old17", "old20", "old24")]
            )
            for sym, kind in paths:
                path = DATA / kind / (sym + ".csv.gz")
                if not path.exists():
                    continue
                px = read_price(path, kind)
                if end <= END:
                    px = px.loc[
                        : (pd.Timestamp(end) + pd.Timedelta(days=35)).strftime(
                            "%Y-%m-%d"
                        )
                    ]
                if px.empty or px.index.min() >= end or px.index.max() < start:
                    continue
                v[:, j] = px.reindex(ix).values
                src[~np.isnan(v[:, j, 1]), j] = 10
                files.append(
                    (t, kind, sym, hashlib.sha256(path.read_bytes()).hexdigest())
                )
                break
        for t, (sym, kind) in HIST.items():
            j = names.index(t)
            path = DATA / kind / (sym + ".csv.gz")
            if not np.isfinite(v[:, j, 1]).any() and path.is_file():
                v[:, j] = read_price(path, kind).reindex(ix).values
                src[np.isfinite(v[:, j, 1]), j] = 10
                files.append(
                    (t, kind, sym, hashlib.sha256(path.read_bytes()).hexdigest())
                )
        np.savez_compressed(
            DATA / "prices.npz",
            dates=cal,
            names=np.array(names),
            values=v,
            source=src,
            bills=bills,
        )
        pd.DataFrame(files, columns=["asset", "source", "symbol", "sha256"]).to_csv(
            OUT / "other_inputs.csv", index=False
        )
        leaps = []
        for t, (st, en) in u.iterrows():
            j = names.index(t)
            x = v[:, j, 1]
            op = v[:, j, 0]
            move = x[1:] / x[:-1] - 1
            gap = op[1:] / x[:-1] - 1
            for h in np.flatnonzero(np.maximum(abs(move), abs(gap)) > 0.35):
                if cal[min(h + 253, len(cal) - 1)] >= st and cal[h + 1] <= en:
                    leaps.append([t, cal[h + 1], round(gap[h], 4), round(move[h], 4)])
        pd.DataFrame(leaps, columns=["asset", "date", "gap", "move"]).to_csv(
            "review.csv", index=False
        )


def reconcile(path):
    # Frozen ex-date audit, never change the start date, ADV or ranking formula.
    # Use reported total-return differences on every securely matched stock-year,
    # retaining the source day's actual intraday ratio and the earlier EXPE check.
    z = pd.read_csv(path)
    q = Prices(END)
    hits = []
    for a in z.itertuples():
        if a.ticker not in q.index or a.ticker in AMBIGUOUS or a.ticker == "EXPE":
            continue
        assert abs(a.alt - a.input) > 0.02 and a.alt > -1 and a.input > -1
        j = q.index[a.ticker]
        i = np.searchsorted(q.dates, a.date)
        assert (
            i > 0
            and q.dates[i] == a.date
            and abs(q.c[i, j] / q.c[i - 1, j] - 1 - a.input) < 1e-8
        ), (a.date, a.ticker)
        factor = (1 + a.alt) / (1 + a.input)
        q.c[i:, j] *= factor
        q.o[i:, j] *= factor
        assert abs(q.c[i, j] / q.c[i - 1, j] - 1 - a.alt) < 1.0e-8
        hits.append(
            (
                a.date,
                a.ticker,
                hashlib.sha256(
                    f"{a.date}|{a.ticker}|{a.alt:.7f}|{a.input:.7f}".encode()
                ).hexdigest(),
            )
        )
    pd.DataFrame(hits, columns=["date", "asset", "change_digest"]).to_csv(
        OUT / "differences.csv", index=False
    )
    return q


def prepare(corrections=None):
    p = reconcile(corrections) if corrections else Prices(END)
    m = earlier()
    qa = []
    all_rows = []
    p.signals = {}
    p.rankings = {}
    c = p.market_legs
    for i in p.ends:
        day = p.dates[i]
        if day < BEGIN:
            continue
        active = m[(m.since <= day) & (m.end > day)].copy()
        assert (
            active.asset.is_unique
            and active.ticker.is_unique
            and 490 <= len(active) <= 510
        ), (day, len(active))
        z = p.rows(i, active)
        all_rows.append(z)
        gone = z[z.end <= END]
        qa.append(
            [
                day,
                len(z),
                z.quoted.sum(),
                z.history.sum(),
                (z.history & z.liquid).sum(),
                z.eligible.sum(),
                len(gone),
                gone.quoted.sum(),
                gone.eligible.sum(),
            ]
        )
        p.signals[i] = market(
            c["SPY"][: i + 1],
            c["QQQ"][p.ends[p.ends <= i]][-10:],
            c["IEF"][i - 126 : i + 1],
            c["GLD"][i - 126 : i + 1],
        )
        for g, n in [("A", 1), ("B", 2)]:
            p.rankings[i, g, n] = ranks(
                z[z.eligible].assign(breadth=np.nan, accel=np.nan), g, n
            )
    p.coverage = pd.DataFrame(
        qa,
        columns=[
            "date",
            "roster",
            "quoted",
            "history",
            "liquid",
            "eligible",
            "former",
            "former_quote",
            "former_eligible",
        ],
    )
    p.f = pd.concat(all_rows, ignore_index=True)
    p.evidence(OUT)
    return p


if __name__ == "__main__":
    import sys

    if len(sys.argv) > 1:
        build(sys.argv[1])
    p = prepare()
    print(p.coverage.iloc[::12, :].to_string(index=False))
    a = (
        p.f[~p.f.quoted]
        .groupby("asset")
        .agg(since=("date", "min"), until=("date", "max"), n=("date", "size"))
        .sort_values("n", ascending=False)
    )
    a.to_csv(OUT / "unquoted.csv")
    print(len(a), " ".join(a.index))
