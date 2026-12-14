"""Second decision engine with alternative size cutoffs and prior-month reported share counts."""

import json

from orders14 import PERIODS
from replica15 import OUT, SIZES, D
from size14 import panel as wide_panel
from transfer15 import claims


def panel(k):
    rows = json.loads((D / (k + ".json")).read_text())
    for r in rows:
        r.update(monthly=True, R=[])
    # The common ledger materializes only candidates, identified after the entire ranking.
    return wide_panel(k, rows)


def build():
    for k in SIZES:
        (OUT / k).mkdir(exist_ok=True)
        p = panel(k)
        claims(p, k, PERIODS)


if __name__ == "__main__":
    build()
