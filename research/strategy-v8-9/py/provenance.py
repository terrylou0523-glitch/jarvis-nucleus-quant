"""Portable per-year fingerprints. Hashes include missingness, names and every data value."""

import hashlib

import duckdb
import numpy as np
from control import INPUT


def partitions():
    result = {}
    with duckdb.connect(config={"threads": "2", "memory_limit": "800MB"}) as conn:
        for label in ("daily", "signals", "extended"):
            date = "d" if label == "daily" else "ym"
            h = hashlib.sha256()
            for year in range(1968, 2025):
                f = INPUT / label / f"y={year}" / "*.parquet"
                batch = conn.sql(
                    f"select * exclude(y) from '{f}' order by {date},id"
                ).fetchnumpy()
                h.update(str(year).encode())
                h.update(str(len(batch["id"])).encode())
                for column in sorted(batch):
                    array = np.ma.asarray(batch[column])
                    h.update(column.encode())
                    h.update(str(array.dtype).encode())
                    h.update(np.ma.getmaskarray(array).tobytes())
                    h.update(np.ascontiguousarray(array.filled(0)).tobytes())
            result[label] = h.hexdigest()
    return result
