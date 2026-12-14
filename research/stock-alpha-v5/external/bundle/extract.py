"""Extract monthly gross REV6, DelBreadth and IndMom returns in decimals from Chen & Zimmermann, October 2026.

Requires Python 3.10+ and duckdb. Run in an empty directory to download public raw data.
"""
import csv
import hashlib
import math
from pathlib import Path
from urllib.request import urlopen
import duckdb

ROOT = "https://huggingface.co/datasets/OpenSourceAP/CrossSection/resolve/Data-Release-2026.10/Portfolios/Full%20Sets%20"
SOURCES = {
    "OP/PredictorPortsFull.parquet": "76599d94beab94cc8973d8a126e8efbed98ee79f677738c55b2389f17387ba96",
    "Alt/PredictorAltPorts_QuintilesVW.parquet": "1c3f424e8b5839226d88b856daed888567f7e5d760a47fc4849ebc65ecd04c93",
    "Alt/PredictorAltPorts_LiqScreen_VWforce.parquet": "e64df0fc189f1a4f4ce3ba39fdbba2ee83dfce871c6bf60f5660cbc9222158db",
}

def fetch(key):
    path = Path(key).name
    if not Path(path).exists():
        with urlopen(ROOT + key, timeout=90) as response:
            data = response.read()
        if hashlib.sha256(data).hexdigest() != SOURCES[key]:
            raise ValueError("Source changed: " + key)
        Path(path).write_bytes(data)
    if hashlib.sha256(Path(path).read_bytes()).hexdigest() != SOURCES[key]:
        raise ValueError("Source changed: " + key)
    return path

def extract(key, signal_name, first_month, top_port):
    rows = duckdb.execute("""
        SELECT date, port, ret / 100., Nlong, Nshort, signallag
        FROM read_parquet(?)
        WHERE signalname=? AND date<DATE '2014-01-01'
        ORDER BY date, port
    """, [fetch(key), signal_name]).fetchall()
    months = {}
    for date, port, ret, nlong, nshort, signal in rows:
        bins = months.setdefault(date,{})
        if port in bins or not math.isfinite(ret):
            raise ValueError("Duplicate or missing observation")
        bins[port] = (ret,nlong,nshort,signal)
    if [12*d.year+d.month-1 for d in months] != list(range(first_month,12*2014)):
        raise ValueError("Incomplete month grid")
    for date, bins in months.items():
        if not {"01", top_port, "LS"} <= bins.keys() or max(bins.keys()-{"LS"}) != top_port:
            raise ValueError("Inconsistent endpoint bins")
        high, low, spread = bins[top_port], bins["01"], bins["LS"]
        if (not math.isclose(high[0]-low[0], spread[0], abs_tol=1e-12)
            or (high[1],low[1]) != spread[1:3] or ((signal_name != "IndMom" or date.month in (1,7)) and not high[3]>low[3])):
            raise ValueError(f"Invalid portfolio spread {signal_name} {date} {high} {low} {spread}")
        months[date] = (spread[0],high[0],low[0],high[1],low[1])
    return months

def emit(signal_name, first_month, top_port, vw_index):
    ew, vw = [extract(list(SOURCES)[i], signal_name, first_month, top_port) for i in [0, vw_index]]
    if ew.keys() != vw.keys():
        raise ValueError("Mismatched dates")
    mismatches = sum(x[3:] != vw[d][3:] for d,x in ew.items())
    print(signal_name,len(ew),"months with differing EW vs VW leg sizes",mismatches)
    with open(signal_name.lower()+".csv","w",newline="") as f:
        writer=csv.writer(f,lineterminator="\n")
        writer.writerow("date ew vw ew_high ew_low vw_high vw_low n_high n_low".split())
        for date,x in ew.items():
            y=vw[date]
            writer.writerow([date,x[0],y[0],*x[1:3],*y[1:3],*x[3:]])

if __name__ == "__main__":
    emit("REV6", 12*1976+8, "05", 1)
    emit("DelBreadth", 12*1980+6, "10", 2)
    emit("IndMom", 12*1926+6, "03", 2)
