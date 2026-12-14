"""Filter three frozen archives by historically eligible symbols. No fills from later listings."""

import gzip
import io
import sys
import zipfile
from pathlib import Path

from acquire import symbols


def get_archives(root):
    wanted = set(symbols()) | {
        "YHOO",
        "TWX",
        "GOOG",
        "FB",
        "AA",
        "BBT",
        "IR",
        "SYMC",
        "WLTW",
        "AGN",
        "CBS",
        "VIAB",
        "VIAC",
        "ABC",
        "PCLN",
        "LTD",
        "FISV",
    }
    for name, kind in [
        ("stock-market-dataset.zip", "old20"),
        ("price-volume-data-for-all-us-stocks-etfs.zip", "old17"),
    ]:
        target = Path("in") / kind
        target.mkdir(exist_ok=True)
        with zipfile.ZipFile(root / name) as z:
            for n in z.namelist():
                if not (n.startswith("Data/Stocks/") or n.startswith("stocks/")):
                    continue
                t = (
                    Path(n)
                    .name.lower()
                    .split(".us.txt")[0]
                    .split(".csv")[0]
                    .replace(".", "-")
                    .replace("_", "-")
                    .upper()
                )
                if t not in wanted:
                    continue
                dest = target / (t + ".csv.gz")
                if z.getinfo(n).file_size > 45 and not dest.exists():
                    dest.write_bytes(gzip.compress(z.read(n), compresslevel=2, mtime=0))
        print(kind, len(list(target.glob("*"))), flush=True)
    target = Path("in/old24")
    target.mkdir(exist_ok=True)
    with zipfile.ZipFile(root / "us-stock-market-history-data-csv.zip") as z:
        with z.open("history.csv") as inp:
            last = None
            buf = io.BytesIO()
            dest = None
            header = next(inp).rsplit(b",", 1)[0] + b"\n"
            for row in inp:
                line, t = row.rstrip().rsplit(b",", 1)
                if t != last:
                    if last is not None and dest:
                        dest.write_bytes(
                            gzip.compress(buf.getvalue(), compresslevel=2, mtime=0)
                        )
                    sym = t.decode().replace(".", "-")
                    dest = target / (sym + ".csv.gz") if sym in wanted else None
                    if dest:
                        if dest.exists():
                            raise ValueError(
                                "Archive not grouped by ticker or directory not empty: "
                                + sym
                            )
                        buf = io.BytesIO()
                        buf.write(header)
                    last = t
                if dest:
                    buf.write(line + b"\n")
            if dest:
                dest.write_bytes(
                    gzip.compress(buf.getvalue(), compresslevel=2, mtime=0)
                )
    print("old24", len(list(target.glob("*"))))


if __name__ == "__main__":
    get_archives(Path(sys.argv[1]))
