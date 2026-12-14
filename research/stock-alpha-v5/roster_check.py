"""Check membership and calendar coverage with no price inputs except date labels."""
from collections import Counter
import csv
import gzip
from pathlib import Path
import sys


def load_rows(path):
    with path.open(encoding="utf-8-sig") as fh:
        return list(csv.DictReader(fh))


def read_dates(path):
    if not path.exists():
        return []
    with gzip.open(path, "rt") as fh:
        assert next(fh).split(",", 1)[0] == "date"
        days = [line.split(",", 1)[0] for line in fh]
    assert sorted(set(days)) == days
    return days


def check(root):
    p = root / "prices"
    months = {
        day[:7]: day
        for day in read_dates(p / "SPY.csv.gz")
        if "2014-12" <= day[:7] <= "2026-06"
    }
    assert len(months) == 139
    snapshots = load_rows(next(root.glob("*Updated*.csv")))
    intervals = load_rows(root / "universe.csv")
    spans = {}
    counts = Counter()
    missing = Counter()
    for day in months.values():
        snapshot = max((r for r in snapshots if r["date"] <= day), key=lambda r: r["date"])
        names = [t.replace(".", "-") for t in snapshot["tickers"].split(",")]
        assert len(names) == len(set(names))
        matching = [
            r["ticker"] for r in intervals
            if r["start_date"] <= day < (r["end_date"] or "9999")
        ]
        assert sorted(names) == sorted(matching)
        for ticker in names:
            counts[ticker] += 1
            if ticker not in spans:
                dates = read_dates(p / f"{ticker}.csv.gz")
                spans[ticker] = (dates[0], dates[-1]) if dates else None
            s = spans[ticker]
            if not s or not s[0] <= day <= s[1]:
                missing[ticker] += 1
    print(dict(months=len(months), tickers=len(counts), total=sum(counts.values()),
               outside_price_dates=sum(missing.values())))


if __name__ == "__main__":
    check(Path(sys.argv[1]) if sys.argv[1:] else Path.cwd())
