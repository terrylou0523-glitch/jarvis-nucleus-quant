import gzip
import sys
from pathlib import Path
from zipfile import ZipFile

import pandas as pd


def subset(root):
    x = pd.read_csv("in/membership.csv")
    keep = set(
        x[
            (x.start_date < "2019-01-01") & (x.end_date.fillna("2100") > "2017-10-01")
        ].ticker
    ) | {"CNDT", "FTV"}
    # Restrict the late 2018 snapshot to the history gaps in vendor coverage.
    focus = keep & set(
        "APC LLL AET MON RHT TSS EVHC CA PX FOXA FOX SCG XL ANDV CCI WCG DISCA DISCK TIF NFX ESRX TWX COL CSRA GGP NFX CHD ALXN CTXS ATVI CERN QEP RAI STJ TWTR SIVB BHF WBA BLL COG FRC HES RTN VAR AABA ANSS CTLT WCG CELG PXD TWTR IPG CTRA WLTW WBD TIF KRFT BMS VIAB DTV".split()
    )
    d = Path("in/nov18")
    d.mkdir(exist_ok=True)
    with ZipFile(root / "nasdaq-and-nyse-stocks-histories.zip") as z:
        for t in sorted(focus):
            f = "full_history/" + t + ".csv"
            if f not in z.namelist():
                continue
            data = z.read(f)
            (d / (t + ".csv.gz")).write_bytes(
                gzip.compress(data, compresslevel=2, mtime=0)
            )


if __name__ == "__main__":
    subset(Path(sys.argv[1]))
