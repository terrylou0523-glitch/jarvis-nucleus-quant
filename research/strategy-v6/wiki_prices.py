import gzip
import io
import sys
from pathlib import Path
from zipfile import ZipFile

import pandas as pd


def unpack(p):
    d = Path("in/old18")
    d.mkdir(exist_ok=True)
    want = set(pd.read_csv("in/membership.csv").ticker) | set(
        "AAL FB YHOO KFT SBUX BHI TSO PCLN WFMI HANS TSLA MKL ACT HLT CCE KRFT BKNG TTM GME WLP AABA DISCA GLD".split()
    )
    with ZipFile(p / "all-us-stocks-since-1996.zip") as z, z.open(z.namelist()[0]) as f:
        head = next(f)
        assert head.startswith(b"ticker,date,open,high,low,close,volume")
        last = None
        buf = io.BytesIO()
        dest = None
        for row in f:
            t = row.split(b",", 1)[0]
            if t != last:
                if dest:
                    dest.write_bytes(
                        gzip.compress(buf.getvalue(), compresslevel=2, mtime=0)
                    )
                last = t
                sym = t.decode().replace("_", "-").replace(".", "-")
                dest = d / (sym + ".csv.gz") if sym in want else None
                if dest:
                    buf = io.BytesIO()
                    buf.write(head)
            if dest:
                buf.write(row)
        if dest:
            dest.write_bytes(gzip.compress(buf.getvalue(), compresslevel=2, mtime=0))
    print(len(list(d.glob("*"))))


if __name__ == "__main__":
    unpack(Path(sys.argv[1]))
