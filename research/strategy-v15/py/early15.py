"""Fixed pre-1995 stress test. No ETF backfill and no presumed merger settlements."""

import hashlib
import json
import os
from contextlib import chdir
from pathlib import Path
from types import SimpleNamespace

import duckdb
import numpy as np
import pandas as pd
from app.p10 import bull_state, rank
from compare15 import simulate
from evaluate11 import reference
from market import switches
from orders14 import Model
from rebuild13 import reconstruct
from replica15 import score
from size14 import V8, frame, ranks, tag
from sleeves import Fund, by_year, performance
from tape import bills, history, index_trail, raw
from trade13 import trade

START = 1970
END = 1994
OUT = Path(
    os.environ.get("EARLY_HOME", Path(__file__).resolve().parents[1] / "out" / "early")
).resolve()
PERIODS = {"linked": (1970, 1994), "first": (1970, 1979), "later": (1980, 1994)}
COSTS = (10, 25, 50)
RECOVERY = (0, 70, 100)


def link_table():
    # Use the same valid links as v14, including expired issuers before 1995.
    path = V8 / "investigation/gvkey_permco_permno.pq"
    with duckdb.connect(config={"threads": "2"}) as db:
        return (
            db.sql(f"""select distinct lpermno::int as id,lpermco::int as firm,
        linkdt::int as start, coalesce(try_cast(linkenddt as int),20991231) as finish
        from read_parquet('{path}') where lpermco>0 and linktype in ('LC','LU','LS')""")
            .df()
            .sort_values(["id", "start", "firm"])
        )


def prepare():
    groups = link_table()
    with chdir(V8):
        dates = np.concatenate([raw(y)[0] for y in range(START - 2, END + 1)])
        index = index_trail("GSPC", dates)
    assert np.all(np.isfinite(index))
    sides = dict(zip(dates.astype(str), switches(index)[0], strict=True))
    side = None
    for h in range(199, len(index)):
        side = bull_state(index[h - 199 : h + 1].tolist(), side)
        if h >= 450:
            assert side == bool(sides[str(dates[h])])
    rows = []
    signals = []
    for year in range(START, END + 1):
        with chdir(V8):
            days, ids, ret, prices, shares = history(year)
        ends = np.flatnonzero(
            (np.diff(days.astype("datetime64[M]").astype(int)) > 0)
            & (days[1:].astype("datetime64[Y]").astype(int) + 1970 == year)
        )
        assert len(ends) == 12
        for h in ends:
            signal = str(days[h])
            day = int(signal.replace("-", ""))
            aliases = (
                groups[(groups.start <= day) & (groups.finish >= day)]
                .set_index("id")
                .firm.to_dict()
            )
            r = ret[h - 251 : h + 1]
            p = prices[h - 19 : h + 1]
            table, num, _ = frame(ids, r, p, shares[h])
            table = table[table.cap_rank <= 500]
            original = ranks(table[table.eligible], aliases)["P"]
            # Rebuild every month with independent scalar scores from the live model.
            cap = np.abs(prices[h].astype(float)) * shares[h]
            all_rows = [
                (-float(v), int(ids[j]), j)
                for j, v in enumerate(cap)
                if v > 0 and np.isfinite(v)
            ]
            slots = [j for _, _, j in sorted(all_rows)[:500]]
            assert len(slots) == 500 and num == len(all_rows)
            scores = score(r, p, slots)
            qualified = [
                (int(ids[j]), int(aliases.get(ids[j], -ids[j])), scores[j])
                for j in slots
                if scores[j] is not None
            ]
            chosen = rank(qualified)
            assert original == chosen[:40] and len(qualified) == table.eligible.sum()
            block = {
                "signal": signal,
                "trade": str(days[h + 1]),
                "bull": bool(sides[signal]),
            }
            signals.append(dict(**block, P=original))
            fingerprint = hashlib.sha256(json.dumps(original).encode()).hexdigest()
            rows.append(
                dict(
                    **block,
                    seen=num,
                    scope=len(slots),
                    valid=len(table),
                    eligible=len(qualified),
                    ranked=len(chosen),
                    missing_ids=sum(ids[j] not in aliases for j in slots),
                    missing_top10=sum(i not in aliases for i in chosen[:10]),
                    digest=fingerprint,
                    rank_same=True,
                )
            )
        if year % 5 == 4:
            print("signals", year, len(rows), flush=True)
    assert len(rows) == len(signals) == 300
    pd.DataFrame(rows).to_csv(OUT / "coverage.csv", index=False)
    return signals


def panel(signals):
    chosen = sorted({t for row in signals for t in row["P"]})
    col = {j: i for i, j in enumerate(chosen)}
    seen = []
    returns = []
    trades = []
    market = []
    with chdir(V8):
        for year in range(START - 1, END + 1):
            dates, ids, vw, r, px, _ = raw(year)
            _, i, j = np.intersect1d(
                chosen, ids, assume_unique=True, return_indices=True
            )
            z = np.full((len(dates), len(chosen)), np.nan, np.float32)
            ok = np.zeros_like(z, dtype=bool)
            z[:, i] = r[:, j]
            ok[:, i] = px[:, j] > 0
            seen.append(dates)
            returns.append(z)
            trades.append(ok)
            market.append(vw)
        cal = np.concatenate(seen)
        cash = bills(cal)
    broad = np.concatenate(market)
    p = SimpleNamespace(
        dates=cal,
        days=cal.astype(str).tolist(),
        bills=cash,
        spy=len(chosen),
        labels=[tag(i) for i in chosen] + ["US"],
        bench={"US": np.cumprod(1.0 + broad)},
        signals={},
        incomplete=False,
    )
    p.returns = np.column_stack([np.concatenate(returns), broad])
    p.tradeable = np.column_stack([np.concatenate(trades), np.isfinite(broad)])
    p.years = cal.astype("datetime64[Y]").astype(int) + 1970
    p.months = cal.astype("datetime64[M]").astype(int)
    p.ends = np.flatnonzero(np.r_[np.diff(p.months) > 0, True])
    p.begins = np.flatnonzero(np.r_[True, np.diff(p.months) > 0])
    p.ypos = {int(y): np.flatnonzero(p.years == y) for y in np.unique(p.years)}
    for h, item in zip(p.begins[p.years[p.begins] >= START], signals, strict=True):
        assert (
            p.days[h] == item["trade"]
            and p.days[h - 1] == item["signal"] < item["trade"]
        )
        p.signals[int(h)] = {**item, "monthly": True, "P": [col[i] for i in item["P"]]}
    return p


def evaluate(p):
    strategy = Model("P", 10)
    grid = []
    annual = []
    orders = []
    receipts = []
    for key, (first, last) in PERIODS.items():
        base = reference(p, "US", first, last)
        lo, hi = base.lo, base.hi
        entries = {}
        last_side = None
        for h, row in p.signals.items():
            if lo <= h < hi and row["bull"] != last_side:
                last_side = row["bull"]
                entries[h - lo] = 1.0 if last_side else 0.25
        values = {"date": p.days[lo:hi]}

        def keep(
            code,
            bps,
            recovery,
            fund,
            n=0,
            err=None,
            *,
            values=values,
            lo=lo,
            first=first,
            last=last,
            key=key,
        ):
            label = f"{code}_{bps}_{recovery}"
            values[label] = fund.nav
            date = "1987-10-19"
            crash = fund.ret[p.days.index(date) - lo] if first <= 1987 <= last else None
            grid.append(
                dict(
                    period=key,
                    series=label,
                    code=code,
                    bps=bps,
                    recovery_pct=None if recovery == "na" else recovery,
                    claims=n,
                    replication_error=err,
                    crash_19871019=crash,
                    **performance(p, fund),
                )
            )
            for year, ret in by_year(p, fund).items():
                annual.append(
                    {"period": key, "series": label, "year": year, "ret": ret}
                )

        keep("US", 0, "na", base)
        for bps in COSTS:
            nav, _ = simulate(base.nav, p.bills[lo:hi] + 1, entries, bps)
            # Include control fees in returns. Do not infer its turnover or unobserved before-cost levels.
            control = Fund(
                lo, hi, nav, nav, *[np.zeros_like(nav) for _ in range(3)], {}
            )
            keep("switch", bps, "na", control)
            for recovery in RECOVERY:
                fund, log = trade(
                    p,
                    strategy,
                    first,
                    last,
                    bps,
                    {},
                    fallback=recovery / 100,
                    detail=True,
                )
                nav, _, n, fees = reconstruct(
                    p, first, last, bps, strategy, {}, fallback=recovery / 100
                )
                err = np.abs(nav / fund.nav - 1).max()
                assert err < 1.0e-8 and n == len(log.receipts)
                assert np.isclose(fund.trade_fee.sum(), fees, rtol=1.0e-8, atol=1.0e-10)
                keep("P10", bps, recovery, fund, n, err)
                assert all(
                    not r["verified"] and r["gross"] == recovery / 100
                    for r in log.receipts
                )
                if bps == 25 and recovery == 70:
                    for item in log.monthly:
                        orders.append(dict(period=key, **item))
                    for claim in log.receipts:
                        receipts.append(dict(period=key, **claim))
        pd.DataFrame(values).to_csv(
            OUT / (key + "_equity.csv.gz"),
            index=False,
            float_format="%.15g",
            compression={"method": "gzip", "mtime": 0},
        )
    report = pd.DataFrame(grid)
    report = report.drop(columns=["turnover", "cash", "rebalance_fees"])
    report.to_csv(OUT / "grid.csv", index=False)
    pd.DataFrame(annual).to_csv(OUT / "annual.csv", index=False)
    pd.DataFrame(orders).to_csv(OUT / "orders.csv", index=False)
    pd.DataFrame(
        receipts,
        columns=["period", "day", "asset", "last_session", "days", "verified", "gross"],
    ).to_csv(OUT / "assumptions.csv", index=False)
    print(
        report[report.bps.isin([0, 25])][
            [
                "period",
                "series",
                "claims",
                "cagr",
                "drawdown",
                "hits",
                "windows",
                "crash_19871019",
            ]
        ].to_string(index=False)
    )


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    evaluate(panel(prepare()))
