"""File-level integrity hints for the input hand-off between versions."""

import hashlib
import json
import os
from pathlib import Path

from vintage import BASE, IN, OTHER, TAPE, V8, V10


def run():
    files = [
        TAPE,
        OTHER,
        Path(os.getenv("COMPETITION", "/dev/shm/v8/competition.parquet")),
        V10 / "in/36405.json",
        V8 / "investigation/cik_gvkey.pq",
        V8 / "investigation/gvkey_permco_permno.pq",
        IN / "VTI.csv.gz",
        IN / "vintage.npz",
    ]
    snapshot = {}
    for f in files:
        with f.open("rb") as h:
            snapshot[f.name] = hashlib.file_digest(h, "sha256").hexdigest()
    (BASE / "inputs.json").write_text(
        json.dumps(snapshot, indent=2, sort_keys=True) + "\n"
    )


if __name__ == "__main__":
    run()
