"""Read the frozen inputs. Stock membership only applies at the signal close."""

import sys
from pathlib import Path

import exchange_calendars as xc
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))
from app import wyckoff

START = "2012-01-01"
END = "2025-12-31"
EXT = "2026-01-28"
# The membership file maps original symbols. Do not use a reused listing's
# history. A blank interval in any input stays blank, no ticker stitching.
AMBIGUOUS = {
    "BBT": ("1900-01-01", "2019-12-09"),
    "DD": ("1900-01-01", "2017-09-01"),
    "IR": ("1900-01-01", "2020-03-03"),
    "PARA": ("2022-02-17", "2025-08-08"),
    "UAA": ("1900-01-01", "2022-06-21"),
    "UA": ("2016-04-08", "2022-06-21"),
}
MULTIPLE = {
    "GOOG": "GOOGL",
    "FOX": "FOXA",
    "NWS": "NWSA",
    "UA": "UAA",
    "DISCK": "DISCA",
}


def calendar(start, end):
    return (
        xc.get_calendar("XNYS", start=start, end=end)
        .sessions.strftime("%Y-%m-%d")
        .to_numpy(dtype="U10")
    )


def roster(root, days, end=END):
    rows = pd.read_csv(root / "membership.csv", dtype=str).fillna(
        {"end_date": "2100-01-01"}
    )
    rows = rows[(rows.end_date > START) & (rows.start_date <= end)]
    names = sorted(rows.ticker.unique())
    mask = np.zeros((len(days), len(names)), bool)
    for t, a, b in rows.itertuples(index=False, name=None):
        # KORS and CPRI describe one issuer, not two contemporaneous constituents.
        if t == "KORS":
            b = "2018-12-31"
        if t == "CPRI":
            a = "2018-12-31"
        mask[:, names.index(t)] |= (days >= a) & (days < b)
    return names, mask


def event_adjust(raw):
    """Adjust previous prices for cash and share events. Volume uses splits only."""
    prices = raw[:, :4].copy()
    close = prices[:, 3]
    splits = np.nan_to_num(raw[:, 5], nan=1.0)
    div = np.nan_to_num(raw[:, 6], nan=0.0)
    with np.errstate(divide="ignore", invalid="ignore"):
        prev = np.roll(close, 1)
        ratio = np.divide(div * splits, prev, out=np.zeros_like(div), where=div != 0)
        factor = (1 - ratio) / splits
    bad = ~np.isfinite(factor) | (factor <= 0) | (splits <= 0)
    bad[0] = False
    factor[0] = 1
    factor[bad] = 1
    splits[bad] = 1
    # Rescaling a complete sequence leaves every event and return unchanged.
    # Ex-date d itself is already on the post-event basis.
    adj = np.r_[np.cumprod(factor[:0:-1])[::-1], 1.0]
    volume = np.r_[np.cumprod(splits[:0:-1])[::-1], 1.0]
    result = np.column_stack((prices * adj[:, None], raw[:, 4] * volume))
    result[bad] = np.nan
    return result


def dolt(root, days, names):
    import duckdb

    con = duckdb.connect()
    con.execute("SET threads=2; SET memory_limit='1200MB'")
    expected = pd.DataFrame({"ticker": [t.replace("-", ".") for t in names]})
    con.register("expected", expected)
    # Files from Jarvis v6. Merge only corporate actions on that same date.
    con.read_parquet(str(root / "prices_raw.parquet")).create_view("tape")
    con.read_csv(str(root / "dividend.csv")).create_view("cash")
    con.read_csv(str(root / "split.csv")).create_view("splits")
    result = np.full((len(days), len(names), 5), np.nan)
    for k in range(0, len(names), 80):
        batch = expected.iloc[k : k + 80]
        con.register("cohort", batch)
        f = con.sql("""SELECT p.ticker,p.date,p.open::DOUBLE AS op,p.high::DOUBLE AS hi,
        p.low::DOUBLE AS lo,p.close::DOUBLE AS cl,volume::DOUBLE as vol,
        coalesce(s.to_factor/s.for_factor,1)::DOUBLE AS scale,
        coalesce(d.amount,0)::DOUBLE AS dv
        FROM tape p SEMI JOIN cohort USING(ticker)
        LEFT JOIN splits s ON p.ticker=s.act_symbol AND p.date=s.ex_date
        LEFT JOIN cash d ON p.ticker=d.act_symbol AND p.date=d.ex_date
        ORDER BY ticker,date""").df()
        if f.duplicated(["ticker", "date"]).any():
            raise ValueError("Duplicate dates in price or action tape")
        f["date"] = f.date.dt.strftime("%Y-%m-%d")
        for t, b in f.groupby("ticker", sort=False):
            j = names.index(t.replace(".", "-"))
            b = b.set_index("date").reindex(days)
            result[:, j] = event_adjust(
                b[["op", "hi", "lo", "cl", "vol", "scale", "dv"]].to_numpy(float)
            )
    return result


def archive(folder, days, names):
    result = np.full((len(days), len(names), 5), np.nan)
    for j, t in enumerate(names):
        f = folder / (t + ".csv.gz")
        if not f.exists():
            continue
        b = pd.read_csv(f, index_col="Date")
        b = b[~b.index.duplicated(keep=False)].reindex(days)
        data = b[["Open", "High", "Low", "Close", "Volume"]].to_numpy(
            dtype=float, copy=True
        )
        with np.errstate(divide="ignore", invalid="ignore"):
            data[:, :4] *= (b["Adj Close"] / b.Close).to_numpy()[:, None]
        result[:, j] = data
    return result


def build(root, primary=True):
    days = calendar("2011-01-01", EXT if primary else "2024-07-03")
    names, member = roster(root, days)
    data = dolt(root, days, names) if primary else archive(root / "old24", days, names)
    for t, (a, b) in AMBIGUOUS.items():
        if t in names:
            data[(days >= a) & (days < b), names.index(t)] = np.nan
    return days, names, member, data


def market(folder):
    days = calendar("1993-01-01", "2026-12-14")
    return days, archive(folder, days, wyckoff.MARKET)
