"""Optional independent daily ETF history for the market study. No broker calls."""

import argparse
import time
from pathlib import Path

import yfinance as yf


def fetch(folder, names, end):
    folder.mkdir(exist_ok=True, parents=True)
    for symbol in names:
        target = folder / f"{symbol}.csv.gz"
        if target.exists():
            continue
        # One official ticker history per ETF, no individual request per day.
        bars = yf.Ticker(symbol).history(
            start="1993-01-01",
            end=end,
            interval="1d",
            auto_adjust=False,
            actions=True,
            prepost=False,
            raise_errors=True,
        )
        if bars.empty or not bars.index.is_unique:
            raise ValueError(symbol)
        bars.index = bars.index.strftime("%Y-%m-%d")
        bars.to_csv(
            target, index_label="Date", compression={"method": "gzip", "mtime": 0}
        )
        print(symbol, len(bars), bars.index[0], bars.index[-1], flush=True)
        time.sleep(1)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path)
    parser.add_argument("--until", default="2026-12-15", help="exclusive")
    args = parser.parse_args()
    fetch(args.folder, ("SPY", "QQQ", "IWM"), args.until)
