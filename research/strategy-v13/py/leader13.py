"""Named strategy only. Verify settlement coverage before displaying performance."""

from evaluate11 import reference
from events13 import FIRST, REF, panel
from inference import consistent
from sleeves import by_year, performance
from trade13 import PRIMARY, RULES, docs, trade


def main():
    for key, first in FIRST.items():
        p = panel(key)
        last = int(p.years[-1])
        reg = docs(key)
        bench = reference(p, REF[key], first, last)
        for bp in (10, 25):
            x, s = trade(p, RULES[PRIMARY], first, last, bp, reg, detail=True)
            assert all(r["verified"] for r in s.receipts)
            z = performance(p, x)
            print(
                key,
                bp,
                [
                    (k, round(z[k], 5))
                    for k in ("cagr", "drawdown", "turnover", "cash", "hits", "windows")
                ],
                "wins",
                consistent(by_year(p, x), by_year(p, bench))["wins"],
                "orders",
                len(s.monthly),
                "ref",
                round(performance(p, bench)["cagr"], 4),
                flush=True,
            )


if __name__ == "__main__":
    main()
