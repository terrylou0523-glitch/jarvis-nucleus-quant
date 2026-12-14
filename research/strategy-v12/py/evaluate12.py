"""Historical replication of the Vanguard transfer. No selection step."""

from unittest.mock import patch

import evaluate11
import numpy as np
import pandas as pd
from exits import MODELS
from rebuild11 import reconstruct
from vintage import OUT, US, discover, make, register12

PERIODS = {"linked": (2005, 2019), "first": (2005, 2011), "later": (2012, 2019)}


def run():
    reg = register12()
    trials = []
    for case in ({}, {"strict": True}, {"edge": True}):
        p = make(**case)
        discover(p)
        folder = OUT / p.test / US
        with (
            patch.object(evaluate11, "OUT", OUT / p.test),
            patch.dict(evaluate11.INDEX, {US: "VTI"}),
        ):
            for name, (start, end) in PERIODS.items():
                evaluate11.write_period(p, name, start, end, reg)
                grid = pd.read_csv(folder / (name + "_grid.csv"))
                assert grid.unknown.max() == 0
                check = pd.read_csv(folder / (name + "_checks.csv"))
                assert check.filter(regex="_unknown$").max().max() == 0
                nav = pd.read_csv(folder / (name + "_equity.csv.gz"))
                for spec in MODELS:
                    for bp in [10, 25]:
                        row = grid[grid.code.eq(spec.code) & grid.bps.eq(bp)].iloc[0]
                        total, exits, redeemed, fee = reconstruct(
                            p, start, end, bp, spec, reg
                        )
                        err = np.max(
                            np.abs(
                                total / nav[spec.code + "_" + str(bp)].to_numpy() - 1.0
                            )
                        )
                        assert (
                            err < 1.0e-8
                            and row.exits == exits
                            and row.payments == redeemed
                        )
                        trials.append(
                            dict(
                                scope=p.test,
                                period=name,
                                code=spec.code,
                                bps=bp,
                                relative_error=err,
                                fees=fee,
                                exits=exits,
                                redemptions=redeemed,
                            )
                        )
                pd.DataFrame(trials).to_csv(
                    OUT / "rebuild.csv", index=False, float_format="%.12g"
                )
                print(p.test, name, len(trials), "replayed", flush=True)


if __name__ == "__main__":
    run()
