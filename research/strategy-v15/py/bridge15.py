"""Construct the 2022-26 filing-share panel, in a stable column order.
Coverage diagnostics only use the older daily archive after proxy rankings are frozen.
"""

import hashlib
import json
import os

import duckdb
import numpy as np
import pandas as pd
from app.p10 import rank, targets
from companies15 import V6
from evaluate11 import save
from events13 import foundation
from months15 import V10, D
from prep10 import read, unadjusted
from replica15 import OUT, score
from size14 import V13
from transfer import prices_to_returns
from transfer15 import extend_ndx

KEY = "filings"


def dolt_history(names):
    q = duckdb.connect(config={"threads": 2, "memory_limit": "500MB"})
    stocks = pd.DataFrame(dict(ticker=sorted(names)))
    q.register("symbols", stocks)
    data = q.sql(
        f"""select p.ticker as asset,p.date::varchar as day,p.close::double as price,p.volume as volume from '{V6}/in/prices_raw.parquet' p semi join symbols using(ticker) where p.date>='2020-10-01' and p.volume>0 and p.close>0"""
    ).df()
    june = pd.DataFrame(
        [
            row
            for f in sorted((D / "monthly").glob("2023-06-30-*.gz"))
            for row in json.loads(__import__("gzip").decompress(f.read_bytes()))["rows"]
        ]
    )
    june = june[june.act_symbol.isin(names)].copy()
    data = pd.concat(
        [
            data,
            june.rename(columns={"act_symbol": "asset", "close": "price"}).assign(
                day="2023-06-30"
            ),
        ],
        ignore_index=True,
    )
    data.price = data.price.astype(float)
    dividends = pd.read_csv(V6 / "in/dividend.csv")
    dividends = (
        dividends[dividends.act_symbol.isin(names)]
        .groupby(["act_symbol", "ex_date"])["amount"]
        .sum()
    )
    splits = pd.read_csv(D / "actions.csv").set_index(["act_symbol", "ex_date"]).split
    out = {}
    for t, g in data.groupby("asset"):
        f = g.sort_values("day").drop_duplicates("day", keep=False).set_index("day")
        f["div"] = [dividends.get((t, d), 0.0) for d in f.index]
        f["split"] = [splits.get((t, d), 1.0) for d in f.index]
        ratio = (1 - f["div"] * f.split / f.price.shift()) / f.split
        ratio = ratio.mask(ratio <= 0, 1).fillna(1)
        f["adj_close"] = f.price * ratio.iloc[::-1].cumprod().iloc[::-1].shift(
            -1, fill_value=1.0
        )
        out[t] = f
    return out


def inputs():
    z = pd.read_csv(D / "capital.csv.gz", keep_default_na=False, low_memory=False)
    for col in ["cap", "price", "cap_n", "shares"]:
        z[col] = pd.to_numeric(z[col], errors="coerce")
    return z[z.day.lt("2026-12-01")]


def augment(z):
    p = foundation(KEY)
    extend_ndx(p)
    from extend15 import restore

    restore(p)
    names = sorted(set(z[z.cap_n.le(500)].asset) - set(p.bylabel))
    paths = {
        t: next(
            (
                d / (t + ".csv.gz")
                for d in [V6 / "in/ya", V10 / "in/quotes", D / "quotes"]
                if (d / (t + ".csv.gz")).exists()
            ),
            None,
        )
        for t in names
    }
    raw = dolt_history([t for t in names if paths[t] is None])
    newadj = []
    newclose = []
    sources = []
    for t in names:
        f = paths[t]
        if f:
            q = read(f)
            nominal = unadjusted(q, "ya")
            source = "Yahoo"
        else:
            q = raw[t]
            nominal = q.price
            source = "Dolt"
        px = nominal.where(q.volume.astype(float) > 0).reindex(p.days).to_numpy()
        adj = q.adj_close.where(q.volume.astype(float) > 0).reindex(p.days).to_numpy()
        newclose.append(px)
        newadj.append(adj)
        sources.append(
            dict(
                asset=t, source=source, first=q.index[0], last=q.index[-1], count=len(q)
            )
        )
    moves, mark = prices_to_returns(np.column_stack(newadj))
    p.labels = p.labels[:-1] + names + ["SPY"]
    p.spy = len(p.labels) - 1
    p.bylabel = {s: i for i, s in enumerate(p.labels[:-1])}
    p.raw = np.column_stack([p.raw, *newclose])
    p.moves = np.column_stack([p.moves, moves])
    p.stock = np.column_stack(
        [p.stock, (np.column_stack(newadj) > 0) & (np.column_stack(newclose) > 0)]
    )
    p.returns = np.column_stack([p.returns[:, :-1], mark, p.returns[:, -1]])
    p.tradeable = np.column_stack([p.stock, p.tradeable[:, -1]])
    assert (
        len(p.labels) == p.returns.shape[1] == p.tradeable.shape[1]
        and p.moves.shape == p.raw.shape == p.stock.shape
    )
    save(pd.DataFrame(sources), OUT / KEY / "additional_sources.csv")
    return p


def prepare():
    (OUT / KEY).mkdir(exist_ok=True)
    z = inputs()
    p = augment(z)
    generated = []
    audit = []
    first = []
    differences = []
    notes = []
    for h in p.month_first:
        if p.years[h] < 2022:
            continue
        d = p.days[h - 1]
        members = z[z.day.eq(d)]
        top = members[members.cap_n.le(500)]
        assert (
            len(top) == top.asset.nunique() == 500
            and (top.public < d).all()
            and (top.filed < d).all()
        )
        ix = [p.bylabel[t] for t in top.asset]
        scores = score(p.moves[h - 252 : h], p.raw[h - 20 : h], ix)
        good = []
        prices = 0
        for r in top.itertuples():
            j = p.bylabel[r.asset]
            price = p.raw[h - 1, j]
            q = np.isfinite(price) and abs(price / r.price - 1) < 0.01
            if q:
                prices += 1
            else:
                differences.append(
                    dict(
                        day=d,
                        asset=r.asset,
                        match=bool(np.isfinite(price)),
                        gap=abs(price / r.price - 1) if np.isfinite(price) else np.nan,
                    )
                )
            if q and scores[j] is not None:
                good.append((r.asset, int(r.cik), scores[j]))
        ranked = rank(good)
        generated.append(
            dict(
                signal=d,
                trade=p.days[h],
                bull=bool(p.guard[h]),
                monthly=True,
                P=[p.bylabel[t] for t in ranked[:40]],
            )
        )
        first.append(
            dict(day=d, top=list(top.asset), ranked=ranked[:40], bull=bool(p.guard[h]))
        )
        audit.append(
            dict(
                signal=d,
                trade=p.days[h],
                bull=bool(p.guard[h]),
                asof=members["asof"].iloc[0],
                public=members.public.iloc[0],
                scope=len(members),
                identified=int((members.cik.gt(0) & members.asset.ne("")).sum()),
                nominal=int(members.price.notna().sum()),
                reported=int(members.shares.notna().sum()),
                cap=int(members.cap.notna().sum()),
                largest=500,
                quoted=prices,
                latest_filing=top.filed.max(),
                oldest_end=top.end.min(),
                by_class=int(top.tag.isin(["cover", "segment"]).sum()),
                eligible=len(good),
                companies=len(ranked),
                digest=hashlib.sha256(json.dumps(ranked[:40]).encode()).hexdigest(),
            )
        )
        notes.extend(
            dict(
                asset=r.asset,
                day=d,
                cik=r.cik,
                accession=r.accession,
                filed=r.filed,
                end=r.end,
                tag=r.tag,
            )
            for r in top.itertuples()
        )
    assert len(generated) == 60
    (D / "filings.json").write_text(json.dumps(generated))
    (D / "membership.json").write_text(json.dumps(first))
    save(pd.DataFrame(audit), OUT / KEY / "coverage.csv")
    pd.DataFrame(differences, columns=["day", "asset", "match", "gap"]).to_csv(
        OUT / KEY / "gaps.csv", index=False
    )
    save(
        pd.DataFrame(notes)
        .drop_duplicates(["asset", "accession", "tag"])
        .drop(columns="day"),
        OUT / KEY / "sources.csv",
    )
    print(
        "Months",
        len(audit),
        "missing or mismatched",
        len(differences),
        sorted(set(v["asset"] for v in differences)),
        flush=True,
    )
    return p


def panel():
    p = augment(inputs())
    p.signals = {
        p.days.index(s["trade"]): s
        for s in json.loads((D / "filings.json").read_text())
    }
    return p


def compare():
    # The old tape enters only for a diagnostic after all proxy ranks have been saved.
    seq = json.loads((D / "membership.json").read_text())[:36]
    old = json.loads((D / "large.json").read_text())[-36:]
    c = duckdb.connect(config={"threads": 2, "memory_limit": "660MB"})
    days = pd.DataFrame(dict(day=pd.to_datetime([v["day"] for v in seq])))
    c.register("wanted", days)
    a = c.sql(
        f"""select id,d::varchar as day,abs(price)as price,abs(price)*shares as cap from '{os.environ["TAPE"]}' inner join wanted on d=day where abs(price)*shares>0 order by 2,4 desc,1"""
    ).df()
    roster = pd.read_csv(V13 / "in/references.csv")
    identity = dict(zip(roster.asset, roster.id))
    z = inputs()
    top = set(t for v in seq for t in v["top"]) - set(identity)
    for t in sorted(top):
        raw = (
            z[z.asset.eq(t) & z.day.lt("2025-01-01") & z.price.notna()]
            .set_index("day")
            .price
        )
        agrees = (
            a[a.day.isin(raw.index) & (a.price / a.day.map(raw) - 1).abs().lt(0.0008)]
            .groupby("id")
            .size()
            .sort_values(ascending=False)
        )
        if (
            len(agrees)
            and agrees.iloc[0] >= 3
            and (len(agrees) == 1 or agrees.iloc[0] > 2 * agrees.iloc[1])
        ):
            identity[t] = int(agrees.index[0])
    obs = []
    positions = [{}, {}]
    state = [False, False]
    for row, orig in zip(seq, old, strict=True):
        d = row["day"]
        assert d == orig["signal"]
        truth = set(a[a.day.eq(d)].id.head(500))
        cap = [identity.get(t) for t in row["top"]]
        picks = [identity.get(t, t) for t in row["ranked"]]
        for j, (bull, ranked) in enumerate(
            [(orig["bull"], orig["P"]), (row["bull"], picks)]
        ):
            positions[j] = targets(bull, ranked, positions[j], state[j])
            state[j] = bull
        common = set(positions[0]) & set(positions[1])
        obs.append(
            dict(
                day=d,
                linked=sum(c is not None for c in cap),
                shared_scope=len(set(cap) & truth),
                same_state=row["bull"] == orig["bull"],
                bull=row["bull"],
                top10_shared=len(set(orig["P"][:10]) & set(picks[:10])),
                target_overlap=sum(
                    min(positions[0][t], positions[1][t]) for t in common
                ),
            )
        )
    diag = pd.DataFrame(obs)
    save(diag, OUT / KEY / "overlap.csv")
    print(
        diag[["linked", "shared_scope", "same_state", "top10_shared"]].mean().to_dict(),
        "holdings",
        diag[diag.bull].target_overlap.mean(),
        flush=True,
    )


if __name__ == "__main__":
    prepare()
    compare()
