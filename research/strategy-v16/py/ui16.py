"""Embed only rounded aggregate results in the two Jarvis clients via their shared template."""

import json
import sys

import pandas as pd
from inputs16 import OUT, ROOT

INDEX = ROOT.parents[1] / "backend/app/static/index.html"
MARK = "      const RISK_HISTORY = "
GROUPS = [
    ("filings", "linked", "申報重排"),
    ("large", "linked", "原大型股"),
    ("large", "later", "原大型股"),
    ("filings", "recent", "申報重排"),
    ("large", "first", "原大型股"),
    ("filings", "overlap", "申報重排"),
    ("sp500", "linked", "當期標普成分股"),
    ("nasdaq", "linked", "納斯達克 100"),
    ("vintage", "linked", "歷史基金大型股"),
    ("vanguard", "linked", "基金披露大型股"),
    ("early", "linked", "早年壓力測試"),
]


def pct(x):
    return round(float(x) * 100, 2)


def aggregate():
    g = pd.read_csv(OUT / "risk_grid.csv")
    periods = []
    for src, period, label in GROUPS:
        cases = g[(g.scope == src) & (g.period == period) & (g.recovery == 0.7)]
        rc = {}
        for row in cases.itertuples():
            key = "delay" if row.lag else str(row.bp)
            rc.setdefault(key, {})[row.code] = [
                pct(v)
                for v in (row.cagr, row.drawdown, row.vol, row.worst_day, row.cash)
            ] + [
                round(row.turnover, 2),
                row.peak,
                row.bottom,
                None if pd.isna(row.recovered) else row.recovered,
            ]
        assert all(len(v) == 8 for v in rc.values()) and len(rc) == 4
        periods.append(dict(label=label, start=row.start, end=row.end, cases=rc))
    summary = pd.read_csv(OUT / "reversal_grid.csv")
    paired = pd.read_csv(OUT / "reversal_pairs.csv")
    extra = pd.read_csv(OUT / "extra_grid.csv")
    more = pd.read_csv(OUT / "extra_pairs.csv")
    reversals = {}
    for k in ("us", "SPY", "overseas", "EWH", "member", "GSPC", "HSI", "additional"):
        s = extra if k == "additional" else summary
        p = more if k == "additional" else paired
        z = s[
            (s.group == k)
            & (s.rule == "confirm")
            & (s.horizon == 63)
            & (s.bp == 25)
            & ~s.spaced
        ].iloc[0]
        x = p[(p.group == k) & (p.rule == "confirm") & (p.horizon == 63)].iloc[0]
        assert z["count"] == x["count"]
        reversals[k] = dict(
            n=int(x["count"]),
            all=int(z.observations),
            held=int(round(x.held * x["count"])),
            joint=int(z.joint_hits),
            delay=int(x.wait_median),
            ret=pct(x["return"]),
            loss=pct(x.adverse10),
            base=pct(x.base_return),
            wait=pct(x["common"]),
            immediate=pct(x.base_common),
        )
    return dict(periods=periods, bottom=reversals)


def update(check=False):
    src = INDEX.read_text().splitlines(keepends=True)
    matches = [i for i, t in enumerate(src) if t.startswith(MARK)]
    assert len(matches) == 1
    row = (
        MARK
        + json.dumps(
            aggregate(), ensure_ascii=False, allow_nan=False, separators=(",", ":")
        )
        + ";\n"
    )
    if check:
        assert src[matches[0]] == row
    else:
        src[matches[0]] = row
        INDEX.write_text("".join(src))


if __name__ == "__main__":
    update("--check" in sys.argv)
