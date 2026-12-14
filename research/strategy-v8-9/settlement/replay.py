"""Replay the ten pre-1995 selections, keeping the loss experiment unchanged."""

import gc
from pathlib import Path

import numpy as np
import pandas as pd
from check_accounts import audit
from evaluate import PERIODS, tag
from inference import bootstrap, consistent
from ledger import run
from market import Tape
from payout import HERE, adjusted, dates_of_drawdown, register
from scores import dump, metrics, yearly


def evaluate(ver, registry):
    out = HERE / "out"
    out.mkdir(exist_ok=True)
    models = pd.read_csv(Path("out") / f"validation{ver}" / "gates.csv").code.tolist()
    p = Tape(1995, 2024, version=ver)
    assert len(models) == 5
    stats = []
    calendar = []
    accounting = []
    inference = []
    payments = []
    stress = []
    pnl = []
    regimes = []
    for era, first, last in PERIODS:
        lo, hi = p.ypos[first][0], p.ypos[last][-1] + 1
        years = int((p.dates[hi - 1] - p.dates[lo]).astype(int)) / 365.2425
        daily = {k: p.baseline(k, first, last) for k in ["US", "SPY", "QQQ"]}
        daily = {k: v for k, v in daily.items() if v is not None}
        benchmark = yearly(p, first, last, daily["US"])
        pairs = {bp: dict(daily) for bp in (10, 25)}
        for c in models:
            for bp in (10, 25):
                start = {"version": ver, "era": era, "code": c, "bps": bp}
                base = run(p, c, first, last, bp, detail=True)
                original = pd.read_csv(f"out/validation{ver}/{era}/grid.csv")
                ref = original.loc[
                    (original.code == c) & (original.bps == bp), "cagr"
                ].item()
                assert (
                    abs(metrics(p, first, last, base.ret, base)["cagr"] - ref) < 1e-10
                )
                for frac in (0.0, 0.7, 1.0):
                    z, log = adjusted(
                        p, c, first, last, bp, registry, prototype=base, fallback=frac
                    )
                    ann = yearly(p, first, last, z.ret)
                    m = metrics(p, first, last, z.ret, z)
                    n = sum(e["source"] != "filings" for e in log)
                    stats.append(
                        dict(
                            **start,
                            unverified_recovery=frac,
                            events=len(log),
                            unverified=n,
                            **m,
                            **consistent(ann, benchmark),
                            **dates_of_drawdown(p, z),
                        )
                    )
                    if frac != 0.7:
                        continue
                    pairs[bp][c] = z.ret
                    calendar.extend(
                        dict(**start, year=y, ret=g, market=benchmark[y])
                        for y, g in ann.items()
                    )
                    check = audit(p, c, first, last, bp, z, registry)
                    assert check["redemptions"] == len(log)
                    accounting.append(dict(version=ver, era=era, **check))
                    if bp != 25:
                        continue
                    payments.extend(dict(**start, **row) for row in log)
                    top = max(z.pnl, key=z.pnl.get)
                    pnl.extend(
                        dict(
                            **start,
                            security=tag(p.ids[t]),
                            profit_after_settlement_fees=v,
                            largest=t == top,
                        )
                        for t, v in z.pnl.items()
                    )
                    carry = np.r_[z.bull[0], z.bull[:-1]]
                    for flag in [True, False]:
                        mask = carry == flag
                        regimes.append(
                            dict(
                                **start,
                                regime="bull" if flag else "bear",
                                days=mask.sum(),
                                compounded=np.prod(1 + z.ret[mask]) - 1,
                                market=np.prod(1 + daily["US"][mask]) - 1,
                            )
                        )
                    for label, options in [
                        ("documented", {}),
                        ("delay", {"delay": 1, "fixed": z.schedule}),
                        ("remove_top", {"exclude": top, "fixed": z.schedule}),
                        ("cash_zero", {"zero_rates": True}),
                        ("cash_only", {"mode": "cash", "prototype": base}),
                        (
                            "equity_deals_minus10",
                            {"mode": "issuer_haircut", "prototype": base},
                        ),
                        ("academic_check", {"mode": "academic", "prototype": base}),
                    ]:
                        alt, ledger = (
                            (z, log)
                            if not options
                            else adjusted(p, c, first, last, bp, registry, **options)
                        )
                        stress.append(
                            dict(
                                **start,
                                variant=label,
                                largest=tag(p.ids[top]),
                                events=len(ledger),
                                missing=sum(
                                    m["source"] == "unverified" for m in ledger
                                ),
                                **metrics(p, first, last, alt.ret, alt),
                            )
                        )
            print(ver, era, c, "ok", flush=True)
        for bp, v in pairs.items():
            pairs_df = pd.DataFrame(v, index=p.days[lo:hi])
            est = bootstrap(pairs_df, years)
            inference.extend(
                est.assign(era=era, version=ver, bps=bp).to_dict("records")
            )
            if era == "linked":
                equity = (1 + pairs_df).cumprod()
                equity.to_csv(
                    out / f"equity_v{ver}_{bp}.csv.gz",
                    index_label="day",
                    float_format="%.12g",
                    compression={"method": "gzip", "mtime": 0},
                )
    for key, rows in [
        ("results", stats),
        ("annual", calendar),
        ("accounts", accounting),
        ("inference", inference),
        ("payments", payments),
        ("sensitivity", stress),
        ("contribution", pnl),
        ("regimes", regimes),
    ]:
        dump(rows, out / f"{key}_v{ver}.csv")
    return pd.DataFrame(stats)


if __name__ == "__main__":
    regs = register()
    for v in [8, 9]:
        results = evaluate(v, regs)
        print(
            results[
                (results.era == "linked")
                & (results.bps == 25)
                & (results.unverified_recovery == 0.7)
            ][["code", "events", "unverified", "cagr", "drawdown", "hits", "wins"]]
            .round(4)
            .to_string(index=False),
            flush=True,
        )
        gc.collect()
