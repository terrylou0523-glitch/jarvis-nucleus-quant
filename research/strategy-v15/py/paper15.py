"""Historical integration test only. Never call publish or write a forward journal.

Replay the exact monthly point-in-time opportunities through Jarvis' live score,
hysteresis, paper target, fee and mark code. This checks implementations, not future
out-of-sample performance. The population is historical, not today's quote directory.
"""

from collections import defaultdict
from datetime import timedelta

import numpy as np
import pandas as pd
from app import p10_tracking as live
from bridge15 import inputs, panel
from months15 import V10
from replica15 import OUT

DEST = OUT / "filings"


def monthly(p, stock, levels):
    data = inputs()
    index = np.load(V10 / "in/resolved.npz")["GSPC"]
    signals = {}
    notes = []
    ciks = {}
    for h, row in sorted(p.signals.items()):
        day = p.days[h - 1]
        days = p.days[h - 500 : h]
        assert live.dates_through(day) == days
        side = live.index_state(
            days, {d: [float(v)] for d, v in zip(days, index[h - 500 : h], strict=True)}
        )
        assert side and side["bull"] == row["bull"]
        pool = data[data.day.eq(day) & data.cap_n.le(500)].sort_values("cap_n")
        scope = [(r.asset, str(int(r.cik)), r.cap, r.price) for r in pool.itertuples()]
        assert len(scope) == 500 and len({t for t, *_ in scope}) == 500
        prices = {}
        for t, cik, _, _ in scope:
            j = p.bylabel[t]
            values = {}
            for k in range(h - 500, h):
                if stock[k, j]:
                    values[p.days[k]] = [float(p.raw[k, j]), float(levels[k, j])]
            prices[t] = values
        result, ranked = live.screen(day, days, scope, prices)
        expected = [p.labels[j] for j in row["P"]]
        same = ranked[:20] == expected[:20]
        valid = not result["missing"]
        ids = {t: c for t, c, *_ in scope}
        ciks[day] = ids
        notes.append(
            dict(
                day=day,
                bull=side["bull"],
                matched=same,
                inputs_valid=valid,
                assessed=result["assessed"],
                short=len(result["short_history"]),
                qualified=result["qualified"],
                missing=" ".join(
                    t + ":" + result["checks"][t] for t in result["missing"]
                ),
                only_in_expected=" ".join(
                    sorted(set(expected[:20]) - set(ranked[:20]))
                ),
                only_in_live=" ".join(sorted(set(ranked[:20]) - set(expected[:20]))),
            )
        )
        signals[day] = dict(
            day=day, index=side, shortlist=result["shortlist"], ready=valid
        )
    pd.DataFrame(notes).to_csv(DEST / "paper_screen.csv", index=False)
    print(
        "screens",
        len(notes),
        "matched",
        sum(n["matched"] for n in notes),
        "fully observed",
        sum(n["inputs_valid"] for n in notes),
        flush=True,
    )
    assert all(n["matched"] for n in notes)
    return signals, ciks


def replay():
    p = panel()
    stock = p.stock
    returns = np.nan_to_num(p.returns[:, :-1], nan=0.0)
    levels = np.cumprod(1.0 + returns, axis=0)
    signals, issuer_snapshots = monthly(p, stock, levels)
    spy = dict(
        zip(p.days, map(float, np.load(V10 / "in/resolved.npz")["SPY"]), strict=True)
    )
    rates = {d[:7]: float(v) * 25200 for d, v in zip(p.days, p.bills, strict=True)}
    for key in ("linked", "overlap", "recent"):
        nav = pd.read_csv(DEST / (key + "_equity.csv.gz"))
        ref = pd.read_csv(DEST / (key + "_grid.csv")).query("bps==25").iloc[0]
        lo = p.days.index(nav.date.iat[0])
        hi = p.days.index(nav.date.iat[-1])
        book = live.begin()
        rows = []
        deltas = []
        guard = []
        ciks = {}
        # Research capital is introduced immediately before the first fill.
        # Remove the one day of pre-fill bill interest and rebase SPY at that close.
        base = 1.0 + p.bills[lo]
        for h in range(lo - 1, hi + 1):
            d = p.days[h]
            old = book
            # Counterfactual ledger equivalence check under the research data convention.
            # The stricter live missing-data condition is measured separately by coverage15.
            ciks.update(issuer_snapshots.get(d, {}))
            s = dict(signals.get(d, dict(day=d)), ready=d in signals)
            clock = live.when(d)[0] + timedelta(minutes=30)
            names = (
                set(old["positions"])
                | set((old.get("pending") or {}).get("weights", {}))
            ) - {"SPY"}
            series = {}
            for t in names:
                j = p.bylabel[t]
                series[t] = {
                    p.days[k]: [float(p.raw[k, j]), float(levels[k, j])]
                    for k in [h - 1, h]
                    if p.stock[k, j]
                }
            book, event = live.advance(old, s, clock, series, spy, rates, ciks)
            if d in signals:
                guard.append((d, event))
            if h == lo - 1:
                continue
            assert event in (
                "LOCKED",
                "FILLED",
                "UNCHANGED",
                "MARKED",
                "INCOMPLETE_MONTH",
            ), (d, event, book["day"])
            wealth = live.money(book) / base
            bench = book["spy"] * spy[p.days[lo - 1]] / spy[p.days[lo]]
            fees = (book["fees"] - old["fees"]) / base
            daily = defaultdict(float)
            daily["BILLS"] = old["cash"] * (p.bills[h] if h > lo else 0.0) / base
            daily["FEES"] = -fees
            for t, amt in old["positions"].items():
                j = p.spy if t == "SPY" else p.bylabel[t]
                daily[t] = amt / base * p.returns[h, j]
            for t, amt in daily.items():
                deltas.append(dict(day=d, asset=t, contribution=amt))
            diff = abs(wealth / (nav.P10_25.iat[h - lo]) - 1.0)
            rows.append(
                dict(
                    day=d,
                    event=event,
                    nav=wealth,
                    reference=nav.P10_25.iat[h - lo],
                    error=diff,
                    spy_error=abs(bench / nav.SPY.iat[h - lo] - 1.0),
                    accounting_error=abs(
                        sum(daily.values())
                        - (wealth - (rows[-1]["nav"] if rows else 1.0))
                    ),
                    fills=book["fills"],
                    drawdown=book["drawdown"],
                )
            )
        test = pd.DataFrame(rows)
        print(
            key,
            "max errors",
            test[["error", "spy_error", "accounting_error"]].max().to_dict(),
            "fills",
            book["fills"],
            "issues",
            [r for r in guard if r[1] == "INCOMPLETE_MONTH"][:8],
            flush=True,
        )
        test.to_csv(DEST / (key + "_paper.csv"), index=False, float_format="%.12g")
        assert test[["error", "spy_error", "accounting_error"]].max().max() < 1.0e-8
        assert abs(ref.drawdown - book["drawdown"]) < 1.0e-8
        if key == "recent":
            data = pd.DataFrame(deltas)
            data.to_csv(
                DEST / "recent_attribution.csv", index=False, float_format="%.12g"
            )
            peak = test.loc[test.day.eq(ref.peak), "nav"].item()
            cut = data[(data.day > ref.peak) & (data.day <= ref.bottom)]
            drawdown = cut.groupby("asset").contribution.sum().sort_values() / peak
            print("peak to trough", drawdown.round(5).to_dict(), flush=True)
            assert abs(drawdown.sum() + ref.drawdown) < 1.0e-8
            idx = pd.Series(np.load(V10 / "in/resolved.npz")["GSPC"], index=p.days)
            gap = (idx / idx.rolling(200).mean() - 1).rename("distance")
            portion = nav[(nav.date >= ref.peak) & (nav.date <= ref.bottom)].set_index(
                "date"
            )
            close = (
                portion[["P10_25", "VTI", "SPY"]]
                / portion.iloc[0][["P10_25", "VTI", "SPY"]]
                - 1.0
            )
            close["distance"] = gap.reindex(close.index)
            by_asset = cut.pivot(
                index="day", columns="asset", values="contribution"
            ).drop(columns=["BILLS", "FEES"])
            close["down"] = (by_asset < 0).sum(axis=1)
            close["up"] = (by_asset > 0).sum(axis=1)
            close.to_csv(DEST / "recent_decline_days.csv", float_format="%.12g")
            drawdown.to_csv(DEST / "recent_decline.csv", float_format="%.12g")


if __name__ == "__main__":
    replay()
