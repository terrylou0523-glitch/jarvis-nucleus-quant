import hashlib

import numpy as np
import pandas as pd
import yfinance as yf
from sec12 import V10, D

dst = D / "VTI.csv.gz"
if not dst.is_file():
    frame = yf.Ticker("VTI").history(
        start="2004-01-01",
        end="2020-01-04",
        auto_adjust=False,
        raise_errors=True,
        timeout=45,
    )
    frame.index = frame.index.strftime("%Y-%m-%d")
    assert frame.index.is_unique
    frame[["Adj Close"]].rename(columns={"Adj Close": "adj_close"}).to_csv(
        dst, index_label="date", compression={"method": "gzip", "mtime": 0}
    )
df = pd.read_csv(dst, index_col="date")
z = pd.read_csv(V10 / "in/VTI.csv.gz", index_col="date")
x = df.join(z, how="inner", rsuffix="_v10")
diff = np.abs(x.adj_close.pct_change() - x.adj_close_v10.pct_change())
print(len(df), len(x), diff.max(), hashlib.sha256(dst.read_bytes()).hexdigest())
assert len(x) > 2500 and diff.max() < 0.0005
