"""Build the read-only Jarvis comparison view from reviewed, checked-in equity series.

No market requests or portfolio writes. All paths include the cost of executed trades.
"""

from __future__ import annotations

import argparse
import csv
import gzip
import itertools
import json
import math
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent
HTML = ROOT.parent / "backend/app/static/index.html"
START = "      // BEGIN REVIEWED BACKTEST PATHS"
STOP = "      // END REVIEWED BACKTEST PATHS"
# Order fixed by eligibility and study scope, never by observed return.
CASES = {
    "P10": [
        ("15/large", "US", "市值首 500 · 全期"),
        ("15/large:first", "US", "市值首 500 · 早期"),
        ("15/large:later", "US", "市值首 500 · 後期"),
        ("15/filings:recent", "VTI", "申報股數估算 · 近期"),
        ("15/filings", "VTI", "申報股數估算 · 連續"),
        ("15/filings:overlap", "VTI", "申報股數估算 · 重疊期"),
        ("15/vintage", "VTI", "基金首 500 · 早期"),
        ("15/vanguard", "VTI", "基金首 500 · 2020 年起"),
        ("15/sp500", "SPY", "標普 500"),
        ("15/sp500:late", "SPY", "標普 500 · 2020 年起"),
        ("15/nasdaq", "QQQ", "納斯達克 100"),
        ("15/lag", "US", "股數延遲一個月"),
        ("15/narrow", "US", "市值首 450"),
        ("15/wider", "US", "市值首 550"),
        ("15/vanguard:recent", "VTI", "基金首 500 · 2025 年起"),
        ("15/sp500:early", "SPY", "標普 500 · 早期"),
        ("15/sp500:recent", "SPY", "標普 500 · 2025 年起"),
        ("15/nasdaq:recent", "QQQ", "納斯達克 100 · 2025 年起"),
        ("15/lag:first", "US", "股數延遲一個月 · 早期"),
        ("15/lag:later", "US", "股數延遲一個月 · 後期"),
        ("15/narrow:first", "US", "市值首 450 · 早期"),
        ("15/narrow:later", "US", "市值首 450 · 後期"),
        ("15/wider:first", "US", "市值首 550 · 早期"),
        ("15/wider:later", "US", "市值首 550 · 後期"),
        ("14/broad", "US", "市值首 2,000"),
        ("14/mid", "US", "市值第 501 至 2,000"),
    ],
    "P20": [
        ("14/large", "US", "市值首 500"),
        ("14/broad", "US", "市值首 2,000"),
        ("14/mid", "US", "市值第 501 至 2,000"),
    ],
    "R10": [
        ("14/broad", "US", "市值首 2,000 · 主測試"),
        ("14/large", "US", "市值首 500"),
        ("14/large:later", "US", "市值首 500 · 後期"),
        ("14/mid", "US", "市值第 501 至 2,000"),
    ],
    "R20": [
        ("14/broad", "US", "市值首 2,000"),
        ("14/large", "US", "市值首 500"),
        ("14/mid", "US", "市值第 501 至 2,000"),
    ],
    "C06-50": [
        ("12/chain/history", "VTI", "基金首 500 · 連續回測"),
        ("12/vintage/history", "VTI", "基金首 500 · 早期"),
        ("11/vanguard", "VTI", "基金首 500 · 近期"),
        ("11/sp500", "SPY", "標普 500"),
        ("11/nasdaq", "QQQ", "納斯達克 100"),
        ("11/history", "US", "美股市值首 500"),
    ],
    "S90": [
        ("10/history", "US", "美股市值首 500"),
        ("10/history:first", "US", "美股市值首 500 · 早期"),
        ("10/history:later", "US", "美股市值首 500 · 後期"),
        ("10/sp500", "SPY", "標普 500"),
        ("10/vanguard", "VTI", "基金首 500"),
    ],
}
for code in ["D08W", "M08M"]:
    CASES[code] = [
        ("13/vintage", "VTI", "基金首 500 · 早期"),
        ("13/vanguard", "VTI", "基金首 500 · 近期"),
        ("13/sp500", "SPY", "標普 500"),
        ("13/sp500:late", "SPY", "標普 500 · 近期"),
    ]


def horizons(scope, period, benchmark, fee, summary):
    """Keep the holding-period audit attached to its exact stock pool and fee."""
    values = []
    with (ROOT / "strategy-v15/out/horizons.csv").open() as stream:
        for r in csv.DictReader(stream):
            if (r["scope"], r["period"], int(r["bps"])) != (scope, period, fee):
                continue
            assert r["control"] == benchmark and r["recovery_pct"] == "-1"
            row = {"years": int(r["years"]), "n": int(r["windows"])}
            if row["n"]:
                row.update(
                    hits=int(r["hits"]),
                    both=int(r["both"]),
                    median=round(100 * float(r["median"]), 2),
                    minimum=round(100 * float(r["minimum"]), 2),
                    begin=r["worst_start"][:7],
                    end=r["worst_end"][:7],
                    blocks=int(r["blocks"]),
                    passed=int(r["block_hits"]),
                )
                assert 0 <= row["both"] <= row["hits"] <= row["n"]
                assert 0 <= row["passed"] <= row["blocks"] <= row["n"]
            values.append(row)
    assert [r["years"] for r in values] == [1, 3, 5, 10, 15, 20]
    assert values[1]["n"] == summary["n"]
    assert values[1].get("hits", 0) == summary["hits"]
    return values


def series(code, case):
    ref, bench, title = case
    folder, _, part = ref.partition(":")
    study, scope = folder.split("/", 1)
    base = ROOT / ("strategy-v" + study) / "out" / scope
    period = part or "linked"
    with (base / (period + "_grid.csv")).open() as stream:
        rows = list(csv.DictReader(stream))
    with gzip.open(base / (period + "_equity.csv.gz"), "rt") as stream:
        daily = list(csv.DictReader(stream))
    start = daily[0]["date"]
    end = daily[-1]["date"]
    days = (date.fromisoformat(end) - date.fromisoformat(start)).days
    assert all(a["date"] < b["date"] for a, b in itertools.pairwise(daily))

    def metrics(name, fee):
        (row,) = [a for a in rows if a["code"] == name and int(a["bps"]) == fee]
        assert row["start"] == start and row["end"] == end
        key = name if not fee else f"{name}_{fee}"
        year = {}
        quarter = {}
        for action in daily:
            when = date.fromisoformat(action["date"])
            mark = float(action[key])
            if not math.isfinite(mark) or mark <= 0:
                raise ValueError(f"Invalid mark {ref} {key} {when}")
            year[when.year] = mark
            quarter[when.year, (when.month - 1) // 3] = round(mark * 100, 2)
        cagr = mark ** (365.2425 / days) - 1
        assert abs(float(row["cagr"]) - cagr) < 1e-9
        assert len(quarter) == 4 * len(year) and len(quarter) >= 8
        yearly = [
            round(100 * (b / a - 1), 2)
            for a, b in zip([1.0, *year.values()], year.values())
        ]
        result = {
            "cagr": round(100 * cagr, 2),
            "drawdown": round(100 * float(row["drawdown"]), 2),
            "hits": int(row["hits"]),
            "n": int(row["windows"]),
            "unknown": int(float(row.get("unknown") or 0)),
            "equity": [100, *quarter.values()],
            "annual": yearly,
        }
        if study == "15" and name == "P10" and fee:
            result["horizons"] = horizons(scope, period, bench, fee, result)
        return result

    return dict(
        title=title,
        start=start,
        end=end,
        benchmark=bench,
        index=metrics(bench, 0),
        **{
            str(b): metrics(code, b)
            for b in ((10, 25, 50) if int(study) >= 14 else (10, 25))
        },
    )


def compile_view():
    lines = [START, "      const AUDITED_PATHS = {"]
    for code, cases in CASES.items():
        lines.append(f'        "{code}": [')
        for case in cases:
            m = series(code, case)
            line = json.dumps(
                m, ensure_ascii=False, allow_nan=False, separators=(",", ":")
            )
            assert "<" not in line
            lines.append("          " + line + ",")
        lines.append("        ],")
    lines.extend(["      };", STOP])
    return "\n".join(lines)


def build(check):
    existing = HTML.read_text()
    assert existing.count(START) == existing.count(STOP) == 1
    result = (
        existing[: existing.index(START)]
        + compile_view()
        + existing[existing.index(STOP) + len(STOP) :]
    )
    if check and existing != result:
        raise SystemExit("Stale chart data. Run python research/build_validation.py")
    if not check:
        HTML.write_text(result)
    print(sum(map(len, CASES.values())), "periods verified in Jarvis.")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument(
        "--check", action="store_true", help="compare to the committed application only"
    )
    build(cli.parse_args().check)
