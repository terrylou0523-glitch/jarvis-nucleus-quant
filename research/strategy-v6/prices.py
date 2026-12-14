"""Event-safe splice of daily historical archives. No strategy returns calculated here."""

import hashlib

import numpy as np
import pandas as pd
from config import DATA, END, ETFS, OUT
from identities import membership

SOURCES = ("ya", "old24", "old20", "old18", "old17", "dolt", "extra", "nov18")
# Restrict ticker-reuse intervals. Explicit economic predecessors only.
ONLY = {
    "EP": [],
    "CPWR": [("old18", "CPWR")],
    "EVHC": [("nov18", "EVHC"), ("old17", "EVHC")],
    "DD_OLD": [("old18", "DD")],
    "DOW_OLD": [("old18", "DOW")],
    "SNDK_OLD": [("old18", "SNDK")],
    "DELL_OLD": [("old18", "DELL")],
    "CEG_OLD": [],
    "UNRESOLVED_AGN": [],
    "PARA_OLD": [("old24", "PARA"), ("dolt", "PARA")],
    "AABA": [("old18", "YHOO"), ("old17", "AABA")],
    "FOX_OLD": [("nov18", "FOX"), ("old18", "FOX"), ("old17", "FOX"), ("dolt", "FOX")],
    "FOXA_OLD": [
        ("nov18", "FOXA"),
        ("old18", "FOXA"),
        ("old17", "FOXA"),
        ("dolt", "FOXA"),
    ],
    "ALTR": [("old18", "ALTR")],
    "DELL": [("ya", "DELL")],
    "SNDK": [("ya", "SNDK")],
    "DOW": [("ya", "DOW")],
    "DD": [("ya", "DD")],
    "IR": [("ya", "IR")],
    "CEG": [("ya", "CEG")],
    "FOX": [("ya", "FOX")],
    "FOXA": [("ya", "FOXA")],
    "SKYD": [("ya", "SKYD")],
    "DAY": [("old24", "DAY"), ("dolt", "CDAY"), ("dolt", "DAY")],
    "HWM": [("ya", "HWM"), ("old20", "ARNC"), ("old18", "ARNC")],
    "ANDV": [
        ("nov18", "ANDV"),
        ("old18", "ANDV"),
        ("old18", "TSO"),
        ("old17", "ANDV"),
        ("dolt", "ANDV"),
    ],
    "TSO": [("old18", "TSO")],
    "DISCA": [("old24", "WBD"), ("old20", "DISCA"), ("dolt", "DISCA")],
    "AGN": [("old20", "AGN"), ("dolt", "AGN")],
    "S": [("old18", "S")],
    "BEAM": [("old18", "BEAM")],
    "GAS": [("old18", "GAS")],
    "GGP": [("nov18", "GGP"), ("old18", "GGP"), ("old17", "GGP"), ("dolt", "GGP")],
    "WBD": [("old24", "WBD"), ("dolt", "WBD")],
    "CTRA": [("old24", "CTRA"), ("old20", "COG"), ("dolt", "CTRA")],
    "BLDR": [("ya", "BLDR")],
    "AVB": [("old24", "AVB"), ("dolt", "AVB")],
    "EQR": [("old24", "EQR"), ("dolt", "EQR")],
    "SOLS": [("ya", "SOLS"), ("dolt", "SOLS")],
}
CUTOFF = {
    "FOXA_OLD": ("", "2019-03-18"),
    "FOX_OLD": ("", "2019-03-18"),
    "SKYD": ("2025-08-07", END),
    "PARA_OLD": ("", "2025-08-06"),
    "AGN": ("2015-06-15", "2020-05-11"),
    "DELL_OLD": ("", "2013-10-30"),
    "ALTR": ("", "2015-12-28"),
    "DD": ("2017-09-01", END),
    "GAS": ("2011-12-13", "2016-07-01"),
    "NWSA": ("2013-06-19", END),
    "NWS": ("2013-06-19", END),
}
ACTIONS = {
    ("DHR", "2016-07-05"): (102.32, 77.42, 49.40, 0.5),
    ("XRX", "2017-01-03"): (8.73, 6.53, 14.845, 0.2),
    ("VTR", "2015-08-18"): (68.52, 60.45, 8.5125, 1.0),
    ("EXPE", "2011-12-21"): (28.55, 27.38 * 0.5, 30.0, 0.5),
}


def source_paths(t, st, en, etf=False):
    # For archived predecessors take an earlier file only when it actually spans the relevant listing.
    if t in ONLY:
        entries = ONLY[t]
    elif etf or (en > END and (DATA / "ya" / (t + ".csv.gz")).exists()):
        entries = [("ya", t)]
    else:
        entries = [
            (k, t) for k in ("ya", "old24", "old20", "nov18", "old18", "old17", "dolt")
        ]
    if (DATA / "extra" / (t + ".csv.gz")).is_file():
        entries = entries + [("extra", t)]
    for s, sym in entries:
        q = DATA / s / (sym + ".csv.gz")
        if q.is_file():
            yield s, sym, q


def read_price(file, kind):
    p = pd.read_csv(file)
    if kind == "nov18":
        p["adj_close"] = p.adjclose
        p["adj_open"] = p.open * p.adjclose / p.close
    if kind in ["old24", "old20", "old17"]:
        p = p.rename(columns={"Date": "date", "Volume": "volume", "Close": "close"})
        adj = p["Adj Close"] if "Adj Close" in p else p.close
        p["adj_open"] = p.Open * (adj / p.close)
        p["adj_close"] = adj
    p = p.drop_duplicates("date", keep=False).set_index("date")
    p["turn"] = p.close * p.volume
    p = p[["adj_open", "adj_close", "turn"]].replace([np.inf, -np.inf], np.nan)
    return p.loc[(p > 0).all(axis=1)].sort_index()


def load_asset(t, cal, st, en, etf=False):
    paths = source_paths(t, st, en, etf)
    start, stop = CUTOFF.get(t, ("", END))
    dates = cal.to_numpy()
    full = np.full((len(cal), 3), np.nan)
    trace = np.zeros(len(cal), dtype=np.uint8)
    files = []
    for s, sym, file in paths:
        # Once a single authoritative file covers the period, do not pad the IPO.
        df = read_price(file, s)
        if df.empty or df.index[-1] < max("2010-11-01", st) or df.index[0] >= en:
            continue
        if t == "PARA_OLD" and s == "dolt":
            df = df.loc["2022-02-17":]
        if t == "CTRA" and s == "dolt":
            df = df.loc["2021-10-04":]
        if t == "HWM" and s == "old20":
            df = df.loc[:"2020-04-01"]
        if t in ("FOXA_OLD", "FOX_OLD") and s == "dolt":
            df = df.loc["2018-09-01":"2019-03-18"]
        if t == "DAY" and sym == "CDAY":
            df = df.loc[:"2024-01-31"]
        if t == "DAY" and sym == "DAY":
            df = df.loc["2024-02-01":]
        if t == "DD_OLD" and s == "old18":
            df = df.loc[:"2017-08-31"]
        if t == "S" and s == "old18":
            df = df.loc[:"2013-07-08"]
        if t == "GGP" and s == "dolt":
            df = df.loc[:"2018-08-28"]
        if t == "ANSS" and s == "ya":
            continue
        if t == "HWM" and s == "old20":
            df = df.loc[:"2019-12-31"]
        if t in ("CTRA", "DAY") and s == "extra":
            df = df.loc["2026-01-23":]
        if t == "CSRA" and s == "ya":
            continue
        if t == "WBD" and s == "dolt":
            df = df.loc["2022-04-11":]
        if (
            t in ("DELL_OLD", "ALTR", "SNDK_OLD", "DOW_OLD", "S", "BEAM", "GAS")
            and s == "old18"
        ):
            df = df.loc[:en]
        df = df.loc[start:stop] if start else df.loc[:stop]
        if df.empty:
            continue
        v = df.reindex(cal).to_numpy(float, copy=True)
        # When a vendor includes data from a later use of the ticker, never
        # extend the historical record more than one month past removal.
        if en < END:
            v[
                dates > (pd.Timestamp(en) + pd.Timedelta(days=35)).strftime("%Y-%m-%d")
            ] = np.nan
        have = np.isfinite(full[:, 1])
        ok = np.isfinite(v[:, 1])
        fill = ok & ~have
        if not fill.any():
            continue
        if not have.any():
            full[fill] = v[fill]
        else:
            both = np.flatnonzero(ok & have)
            if not len(both):
                # Independent successor histories require a verified 1:1 symbol change.
                # No silent left join across different instruments.
                if t != "DAY" or sym != "DAY":
                    continue
                i = np.flatnonzero(ok)[0]
                prior = np.flatnonzero(have)[-1]
                if not 1 <= i - prior <= 3 or not 0.7 < v[i, 0] / full[prior, 1] < 1.3:
                    continue
                full[fill] = v[fill]
            else:
                ids = np.flatnonzero(fill)
                last = np.searchsorted(both, ids)
                anchor = both[np.maximum(last - 1, 0)]
                # Splice on a common quote at the boundary. Only a multiplicative
                # constant is borrowed on a pre-history, never a future return.
                scale = full[anchor, 1] / v[anchor, 1]
                if len(both) >= 20:
                    # Reject unrelated same-ticker issuers by overlap, separately for each
                    # source combination. Price series themselves remain as-of.
                    a = np.diff(np.log(full[both, 1]))
                    b = np.diff(np.log(v[both, 1]))
                    if np.median(np.abs(a - b)) > 0.003:
                        continue
                full[ids, :2] = v[ids, :2] * scale[:, None]
                full[ids, 2] = v[ids, 2]
        trace[fill] = SOURCES.index(s) + 1
        files.append(
            (s, sym, int(fill.sum()), hashlib.sha256(file.read_bytes()).hexdigest())
        )
        if s == "ya" and t != "HWM":
            break
    # Independently corroborated distribution legs. Sum the old share and
    # distributed shares at the open, immediately reinvesting the proceeds
    # in the continuing share. Use a common scale so intraday prices are not
    # distorted and later returns remain intact. EXPE involved a reverse split.
    for (symbol, day), (prev, op, distributed, ratio) in ACTIONS.items():
        if symbol != t:
            continue
        j = cal.get_loc(day)
        gross = (op + distributed * ratio) / prev
        old = full[j, 0] / full[j - 1, 1]
        assert np.isfinite(old) and 0.6 < gross < 1.5
        full[:j, :2] *= old / gross
    return full, trace, files


def build():
    memb = membership()
    memb.to_csv(OUT / "identities.csv", index=False)
    union = (
        memb.groupby("asset").agg(st=("start", "min"), en=("end", "max")).T.to_dict()
    )
    assert not set(ETFS) & set(union)
    names = ETFS + sorted(union)
    base = pd.read_csv(DATA / "regime-prices.csv", index_col="date")
    cal = base.loc["2003-01-01":END].index
    assert cal.is_unique and cal.is_monotonic_increasing and cal[-1] == END
    allp = np.full((len(cal), len(names), 3), np.nan)
    trace = np.zeros(allp.shape[:2], dtype=np.uint8)
    audit = []
    faults = []
    for i, t in enumerate(names):
        a, src, files = load_asset(
            t, cal, **union.get(t, dict(st="2003-01-01", en=END)), etf=t in ETFS
        )
        allp[:, i] = a
        trace[:, i] = src
        audit.extend((t, k, u, l, h) for k, u, l, h in files)
        ok = np.isfinite(a[:, 1])
        ids = np.flatnonzero(ok)
        if len(ids) > 1:
            ret = a[ids[1:], 1] / a[ids[:-1], 1] - 1
            gap = a[ids[1:], 0] / a[ids[:-1], 1] - 1
            jumps = (np.maximum(abs(ret), abs(gap)) > 0.36) & (np.diff(ids) < 5)
            for j in np.flatnonzero(jumps):
                r = ids[j + 1]
                if cal[r] > "2010-10-01" and (
                    t in ETFS
                    or (
                        cal[r] < union[t]["en"]
                        and cal[min(len(cal) - 1, r + 252)] >= union[t]["st"]
                    )
                ):
                    faults.append(
                        (
                            t,
                            cal[r],
                            round(gap[j], 4),
                            round(ret[j], 4),
                            src[ids[j]],
                            src[r],
                        )
                    )
        if i % 200 == 0:
            print(i, t, len(faults), flush=True)
    for j, t in enumerate(("SPY", "QQQ", "IEF")):
        v = allp[:, names.index(t), :2]
        test = base.loc[cal, [t + "_open", t + "_close"]].to_numpy()
        assert np.isfinite(v).all(), t
        assert np.nanmax(abs(v / test - 1)) < 0.001, (t, np.nanmax(abs(v / test - 1)))
    rates = base.IRX.ffill(limit=5).reindex(cal).fillna(0).to_numpy() / 100
    np.savez_compressed(
        DATA / "prices.npz",
        dates=cal.to_numpy(dtype="U10"),
        names=np.array(names),
        values=allp,
        source=trace,
        bills=rates,
    )
    pd.DataFrame(
        audit, columns=["asset", "source", "source_ticker", "observations", "sha256"]
    ).to_csv(OUT / "files.csv", index=False)
    pd.DataFrame(faults, columns=["asset", "date", "gap", "move", "from", "to"]).to_csv(
        "jumps.csv", index=False
    )
    print(
        "assets",
        len(names),
        "jumps",
        len(faults),
        "records",
        np.isfinite(allp[:, :, 1]).sum(),
    )


if __name__ == "__main__":
    build()
