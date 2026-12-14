"""Verify all size test runs using the separate synthetic-units reconstruction."""

import numpy as np
import pandas as pd
from evaluate14 import COSTS, save
from orders14 import PERIODS, TRIALS, register
from rebuild13 import reconstruct
from size14 import OUT, RANGES, panel


def verify():
    rows = []
    for u in RANGES:
        p = panel(u)
        reg = register()
        for key, (start, end) in PERIODS.items():
            g = pd.read_csv(OUT / u / (key + "_grid.csv"))
            actual = pd.read_csv(OUT / u / (key + "_equity.csv.gz"))
            for m in TRIALS:
                for b in COSTS:
                    r = g[(g.code == m.code) & (g.bps == b)].iloc[0]
                    nav, sold, pay, fee = reconstruct(p, start, end, b, m, reg)
                    expected = actual[m.code + "_" + str(b)].to_numpy()
                    err = np.max(np.abs(nav / expected - 1.0))
                    assert err < 1.0e-8 and sold == r.exits and pay == r.payments, (
                        u,
                        key,
                        m.code,
                        b,
                        err,
                        sold,
                        r.exits,
                        pay,
                        r.payments,
                    )
                    rows.append(
                        dict(
                            universe=u,
                            period=key,
                            code=m.code,
                            bps=b,
                            days=len(nav),
                            exits=sold,
                            payments=pay,
                            total_fees=fee,
                            max_relative_error=err,
                        )
                    )
            print(
                u,
                key,
                len(rows),
                "relative error through all checks",
                max(r["max_relative_error"] for r in rows),
                flush=True,
            )
            save(pd.DataFrame(rows), OUT / "rebuild.csv")


if __name__ == "__main__":
    verify()
