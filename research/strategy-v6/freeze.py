"""Pin the exact executable model plus event ledger and data provenance, before final evaluation."""

import json
from pathlib import Path

from config import DATA, OUT
from fit import sha

here = Path(__file__).resolve().parent
modules = "config.py panel.py events.py execution.py identities.py prices.py resample.py rules.py fit.py evaluate.py verify.py".split()
data = "settlements_training.csv settlements_validation.csv regime-prices.csv membership.csv flow_checked.csv quarters.csv quarters_extra.csv mapping_extra.csv linked.csv roster_exceptions.csv".split()


def write():
    base = OUT / "training"
    lock = json.loads((base / "lock.json").read_text())
    assert lock["archive_sha256"] == sha(DATA / "prices.npz")
    assert all(sha(base / name) == h for name, h in lock["files"].items())
    sealed = {f: sha(here / f) for f in modules}
    sealed.update({f: sha(DATA / f) for f in data})
    (base / "source_lock.json").write_text(
        json.dumps(sealed, sort_keys=True, indent=2) + "\n"
    )


if __name__ == "__main__":
    write()
