"""Separate the observable earnings reaction from the older trend. No P&L is read here."""

import hashlib
import json
from types import SimpleNamespace

import numpy as np
import pandas as pd
from evaluate import tag
from links13 import OUT, V10, V12, D
from market import switches
from patch10 import issuers
from transfer import NPORT, SP, eligible_members, prices_to_returns

PAST = "vintage"
FIRST = {PAST: 2005, NPORT: 2020, SP: 2012}
LAST = {PAST: 2019, NPORT: 2026, SP: 2026}
REF = {PAST: "VTI", NPORT: "VTI", SP: "SPY"}


def foundation(key):
    p = SimpleNamespace(universe=key)
    if key == PAST:
        q = np.load(V12 / "in/vintage.npz")
        p.labels = [tag(v) for v in q["ids"]]
        p.dates = q["dates"]
        p.raw = q["raw"]
        p.moves = q["changes"]
        p.stock = p.raw > 0
        r = p.moves
        p.bills = q["interest"]
        p.guard = q["isbull"]
        p.bench = {"VTI": q["vti"], "SPY": q["spy"]}
        f = pd.read_csv(V12 / "in/book.csv")
        f["public"] = f["asof"].map(
            pd.read_csv(V12 / "out/reports.csv").set_index("asof").public
        )
        f["asset"] = f.security
        p.book = f[["asset", "public", "asof"]].rename(columns={"asof": "qd"})
        p.book["t"] = p.book.asset
        p.book["dt"] = p.book.qd
        p.sp = None
        comp = pd.read_csv(D / "company.csv")
        comp["asset"] = comp.id.map(tag)
        p.groups = comp[comp.company > 0]
    else:
        q = np.load(V10 / "in/resolved.npz")
        p.dates = q["dates"].astype("datetime64[D]")
        p.raw = q["close"]
        adj = q["adj"]
        p.labels = q["names"].tolist()
        j = p.labels.index("WFM")
        mask = p.dates > np.datetime64("2017-08-25")
        p.raw[mask, j] = np.nan
        adj[mask, j] = np.nan
        p.moves, r = prices_to_returns(adj)
        p.stock = (p.raw > 0) & (adj > 0)
        p.bills = q["bills"]
        p.guard = np.r_[False, switches(q["GSPC"])[0][:-1]]
        p.bench = {k: q[k] for k in ("VTI", "SPY", "QQQ")}
        p.sp = issuers(pd.read_csv(V10 / "in/membership.csv"))
        p.book = pd.read_csv(V10 / "in/matched.csv")
        p.book["public"] = p.book.qd.map(
            pd.read_csv(V10 / "out/reports.csv").set_index("asof").public
        )
        p.groups = pd.read_csv(D / "company.csv").merge(
            pd.read_csv(D / "references.csv")[["id", "asset"]], on="id"
        )
    p.days = p.dates.astype(str).tolist()
    p.spy = len(p.labels)
    p.bylabel = {k: i for i, k in enumerate(p.labels)}
    p.labels.append("SPY")
    p.years = p.dates.astype("datetime64[Y]").astype(int) + 1970
    p.months = p.dates.astype("datetime64[M]").astype(int)
    week = pd.DatetimeIndex(p.dates).to_period("W-FRI").asi8
    p.month_first = 1 + np.flatnonzero(np.diff(p.months) > 0)
    p.week_first = 1 + np.flatnonzero(np.diff(week) > 0)
    p.begins = np.r_[0, p.month_first]
    p.ends = np.r_[p.month_first - 1, len(p.days) - 1]
    p.ypos = {int(y): np.flatnonzero(p.years == y) for y in np.unique(p.years)}
    p.incomplete = key != PAST
    spy = p.bench["SPY"]
    p.returns = np.column_stack([r, np.r_[np.nan, spy[1:] / spy[:-1] - 1.0]])
    p.tradeable = np.column_stack([p.stock, np.isfinite(spy)])
    return p


def timing(days, reported, filed):
    # base is strictly before the event. An after-hours filing cannot create a same-date reaction.
    eligible = np.searchsorted(days, filed, side="right")
    base = np.searchsorted(days, reported, side="left") - 1
    return base, eligible


def dated_events(p):
    kind = "vintage" if p.universe == PAST else "transfer"
    events = pd.read_csv(D / (kind + ".csv.gz"))
    events["j"] = events.asset.map(p.bylabel)
    assert events.j.notna().all()
    events["base"], events["h"] = timing(
        p.dates,
        events.reported.to_numpy("datetime64[D]"),
        events.filed.to_numpy("datetime64[D]"),
    )
    valid = (events.base >= 0) & (events.h < len(p.days)) & (events.h > events.base)
    x = (
        events[valid]
        .sort_values(["j", "h", "reported", "filed", "accession"])
        .drop_duplicates(["j", "h"], keep="last")
    )
    closed = x.h.to_numpy()
    before = x.base.to_numpy()
    assert np.all(np.array(p.days)[closed] > x.filed.to_numpy(str))
    assert np.all(np.array(p.days)[before] < x.reported.to_numpy(str))
    j = x.j.to_numpy(dtype=int)
    val = p.moves
    good = np.isfinite(val) & (val > -1) & p.stock
    logs = np.where(good, np.log1p(np.where(good, val, 0.0).astype(float)), 0.0)
    c = logs.cumsum(0)
    counts = (~good).cumsum(0, dtype=np.int32)
    eligible = (counts[closed, j] - counts[before, j] == 0) & p.stock[before, j]
    ref = p.bench["SPY"]
    event = (c[closed, j] - c[before, j]) - np.log(ref[closed] / ref[before])
    x = x.copy()
    x["shock"] = np.where(eligible, event, np.nan)
    x["observed"] = np.array(p.days)[closed]
    raw = np.full((len(p.days), p.spy), -1, dtype=np.int32)
    x = x.reset_index(drop=True)
    raw[closed, j] = np.arange(len(x))
    latest = np.maximum.accumulate(raw, axis=0)
    p.filings = x
    p.latest = latest
    p.shock = x.shock.to_numpy()
    p.observed = x.h.to_numpy()
    p.last_public = x.filed.to_numpy()
    p.last_report = x.reported.to_numpy()
    p.last_cik = x.cik.to_numpy()
    p.prefix = c
    p.counts = counts
    return x


def features(p, day, slots):
    history = p.moves[day - 251 : day + 1, slots]
    ok = np.isfinite(history) & (history > -1)
    good = (
        (p.raw[day, slots] >= 5)
        & p.stock[day, slots]
        & (p.stock[day - 19 : day + 1, slots].sum(0) >= 18)
        & (ok.sum(0) >= 240)
        & ok[-21:].all(0)
    )
    j = slots[good]
    rows = p.latest[day, j]
    active = (rows >= 0) & ((day - p.observed[rows]) < 63)
    e = np.where(active, p.shock[rows], np.nan)
    m = p.prefix[day, j] - p.prefix[day - 126, j]
    base = m - np.log(p.bench["SPY"][day] / p.bench["SPY"][day - 126]) - e
    frame = pd.DataFrame(
        {"M": m, "E": e, "prior": base, "event_id": np.where(active, rows, -1)}, index=j
    )
    ranks = frame[["E", "prior"]].rank(pct=True, method="average")
    frame["D"] = (ranks.E + ranks.prior) / 2
    assert not frame.index.duplicated().any() and len(frame) > 395
    return frame


SAME = {
    "GOOG": "GOOGL",
    "BRK-A": "BRK-B",
    "NWS": "NWSA",
    "FOX": "FOXA",
    "FOX_OLD": "FOXA_OLD",
    "DISCK": "DISCA",
    "UA": "UAA",
    "HEI-A": "HEI",
    "LBTYK": "LBTYA",
    "LSXMK": "LSXMA",
    "FWONA": "FWONK",
    "LBRDK": "LBRDA",
}


def company_groups(p, frame, day):
    di = int(p.days[day].replace("-", ""))
    use = p.groups[(p.groups.start <= di) & (p.groups.finish >= di)]
    aliases = use.set_index("asset").company.to_dict()
    byissuer = {}
    for t in frame.index:
        name = p.labels[int(t)]
        alias = SAME.get(name, name)
        key = "k" + str(aliases.get(alias, alias))
        if int(frame.at[t, "event_id"]) >= 0:
            cik = p.last_cik[int(frame.at[t, "event_id"])]
            key = byissuer.setdefault(cik, key)
        byissuer[name] = key
    return byissuer


def rank_lists(p, frame, day):
    groups = company_groups(p, frame, day)
    result = {}
    x = frame[frame.M > 0]
    for col in ["M", "E", "D"]:
        z = x
        if col in ("E", "D"):
            z = z[z.E > 0]
        if col == "D":
            z = z[z.prior > 0]
        ranked = z[col].round(12).sort_values(ascending=False, kind="stable").index
        selected = []
        companies = set()
        for t in ranked:
            ident = groups[p.labels[int(t)]]
            if ident in companies:
                continue
            selected.append(int(t))
            companies.add(ident)
            if len(selected) == 32:
                break
        result[col] = selected
    return result


def prepare(key):
    p = foundation(key)
    x = dated_events(p)
    print(key, "documents inside tape", len(x), "priced", x.shock.count(), flush=True)
    folder = OUT / key
    folder.mkdir(exist_ok=True)
    month = set(p.month_first)
    week = set(p.week_first)
    audits = []
    instructions = []
    cross = []
    for h in sorted(month | week):
        if p.years[h] < FIRST[key]:
            continue
        day = h - 1
        signal = p.days[day]
        roster, asof, public = eligible_members(
            signal, p.sp, p.book, SP if key == SP else NPORT
        )
        roster = roster.sort_values("asset")
        slots = roster.asset.map(p.bylabel).to_numpy(dtype=int)
        frame = features(p, day, slots)
        lists = rank_lists(p, frame, day)
        bull = bool(p.guard[h])
        date = p.days[h]
        block = dict(
            signal=signal,
            trade=date,
            h=int(h),
            weekly=h in week,
            monthly=h in month,
            bull=bull,
            **lists,
        )
        instructions.append(block)
        valid = frame[frame.E.notna()]
        idx = valid.event_id.to_numpy()
        assert np.all(p.last_public[idx] < signal) and np.all(p.observed[idx] <= day)
        audits.append(
            dict(
                signal=signal,
                trade=date,
                weekly=h in week,
                monthly=h in month,
                bull=bull,
                asof=asof,
                public=public,
                universe=len(slots),
                quoted=int(p.stock[day, slots].sum()),
                eligible=len(frame),
                has_event=int((frame.event_id >= 0).sum()),
                measured=len(valid),
                positive=int((valid.E > 0).sum()),
                passing=int(((valid.M > 0) & (valid.E > 0) & (valid.prior > 0)).sum()),
                digest=hashlib.sha256(json.dumps(lists).encode()).hexdigest(),
            )
        )
        if h in month:
            z = valid.copy().reset_index(names="slot")
            z["h"] = int(h)
            cross.append(z)
    p.signals = {r["h"]: r for r in instructions}
    (D / (key + "_orders.json")).write_text(json.dumps(instructions))
    pd.concat(cross, ignore_index=True).to_csv(
        D / (key + "_cross.csv.gz"),
        index=False,
        compression={"method": "gzip", "mtime": 0},
    )
    pd.DataFrame(audits).to_csv(folder / "coverage.csv", index=False)
    print(
        key,
        "points",
        len(audits),
        "average event coverage",
        round(
            sum(a["measured"] for a in audits) / sum(a["eligible"] for a in audits), 4
        ),
        flush=True,
    )
    return p


def panel(key):
    p = foundation(key)
    p.signals = {
        z["h"]: z for z in json.loads((D / (key + "_orders.json")).read_text())
    }
    assert all(
        p.days[t - 1] == x["signal"] < p.days[t] == x["trade"]
        for t, x in p.signals.items()
    )
    return p


if __name__ == "__main__":
    for u in FIRST:
        prepare(u)
