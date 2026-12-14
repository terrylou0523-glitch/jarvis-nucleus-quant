"""Signals with an explicit information boundary. Only return ratios enter the simulator."""

import hashlib
import warnings
from pathlib import Path

import numpy as np
import pandas as pd
from config import DATA, ETFS, OUT, START, TRAIN_END
from events import attach_asof
from identities import membership
from rules import market, ranks


class Prices:
    def __init__(self, cutoff):
        with np.load(DATA / "prices.npz", allow_pickle=False) as z:
            q = np.searchsorted(z["dates"], cutoff, side="right")
            self.names = z["names"].tolist()
            self.index = {t: i for i, t in enumerate(self.names)}
            self.dates = z["dates"][:q].copy()
            v = z["values"][:q].copy()
            self.source = z["source"][:q].copy()
            self.rates = z["bills"][:q].copy()
        assert self.dates[-1] == cutoff and len(self.index) == v.shape[1]
        self.o, self.c, self.turn = v.transpose(2, 0, 1)
        self.months = np.array([d[:7] for d in self.dates])
        self.starts = np.flatnonzero(np.r_[False, self.months[1:] != self.months[:-1]])
        self.ends = self.starts - 1
        self.days = np.diff(self.dates.astype("datetime64[D]")).astype(int)
        assert (self.days > 0).all() and (self.days <= 7).all()
        # Collect the previous close's known bill quote at the opening, credited to the next open.
        self.interest = np.zeros(len(self.dates))
        self.interest[1:-1] = (
            self.days[1:] * self.rates[:-2] / (360 - 91 * self.rates[:-2])
        )
        self.year = np.array([int(d[:4]) for d in self.dates])
        self.market_legs = {
            t: self.c[:, self.index[t]] for t in ("SPY", "QQQ", "IEF", "GLD")
        }
        self.cutoff = cutoff
        self.cache = {}

    def rows(self, i, members):
        idx = members.asset.map(self.index).to_numpy()
        day = self.dates[i]
        assert len(set(idx)) == len(idx), (
            day,
            members[members.duplicated("asset")].to_string(),
        )
        a = self.c[i - 252 : i + 1, idx]
        v = self.turn[i - 19 : i + 1, idx]
        stock = members.kind.eq("stock").to_numpy()
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", RuntimeWarning)
            adv = np.nanmean(v, axis=0)
            history = (np.isfinite(a[1:]).sum(0) >= 240) & (np.isfinite(v).sum(0) >= 18)
            milestones = np.isfinite(a[[-1, -22, -64, -127, -253]]).all(0)
            eligible = history & milestones & (adv >= np.where(stock, 20e6, 1e6))
            z = members.copy()
            z["adv"] = adv
            z["date"] = day
            z["quoted"] = np.isfinite(a[-1])
            z["history"] = history & milestones
            z["liquid"] = adv >= np.where(stock, 20e6, 1e6)
            for lag in (63, 126, 252, 504, 756):
                z[f"r{lag}"] = a[-1] / self.c[i - lag, idx] - 1
            for lag in (126, 252):
                z[f"l{lag}"] = a[-22] / self.c[i - lag, idx] - 1
            z["near"] = a[-1] / np.nanmax(a[1:], axis=0)
            z["vol"] = np.nanstd(a[-63:] / a[-64:-1] - 1, axis=0, ddof=1)
        unique = (
            z[eligible]
            .sort_values(["adv", "ticker"], ascending=[False, True])
            .drop_duplicates("issuer")
            .index
        )
        z["eligible"] = z.index.isin(unique)
        return z

    def features(self):
        membership_file = membership().rename(columns={"start": "since"})
        membership_file["kind"] = "stock"
        funds = pd.DataFrame(
            dict(
                ticker=ETFS,
                issuer=ETFS,
                since="2003-01-01",
                asset=ETFS,
                kind="etf",
                end="2100-01-01",
            )
        )
        panels = []
        qa = []
        for i in self.ends:
            day = self.dates[i]
            if day < "2006-12-01":
                continue
            keep = [funds]
            if day >= "2011-12-01":
                active = membership_file[
                    (membership_file.since <= day) & (day < membership_file.end)
                ]
                assert active.ticker.is_unique and 490 <= len(active) <= 510, (
                    day,
                    len(active),
                )
                keep.append(active)
            z = self.rows(i, pd.concat(keep, ignore_index=True))
            s = z[z.kind == "stock"]
            if len(s):
                gone = s[s.end < "2099"]
                qa.append(
                    [
                        day,
                        len(s),
                        s.quoted.sum(),
                        s.history.sum(),
                        (s.history & s.liquid).sum(),
                        s.eligible.sum(),
                        len(gone),
                        gone.quoted.sum(),
                        gone.eligible.sum(),
                    ]
                )
            panels.append(
                z[z.eligible][
                    [
                        "date",
                        "kind",
                        "asset",
                        "ticker",
                        "issuer",
                        "since",
                        "adv",
                        "r63",
                        "r126",
                        "r252",
                        "r504",
                        "r756",
                        "l126",
                        "l252",
                        "near",
                        "vol",
                    ]
                ]
            )
        coverage = pd.DataFrame(
            qa,
            columns="date roster quoted history liquid eligible former former_quote former_eligible".split(),
        )
        f = attach_asof(pd.concat(panels, ignore_index=True), self.cutoff)
        assert (
            not f.duplicated(["date", "issuer"]).any()
            and not f.duplicated(["date", "ticker"]).any()
        )
        return f, coverage

    def prepare(self):
        f, coverage = self.features()
        self.f = f
        self.coverage = coverage
        self.signals = {}
        self.rankings = {}
        for day, x in f.groupby("date"):
            i = int(np.searchsorted(self.dates, day))
            assert self.dates[i] == day
            c = self.market_legs
            qqq = c["QQQ"][self.ends[self.ends <= i]]
            self.signals[i] = market(
                c["SPY"][: i + 1],
                qqq[-10:],
                c["IEF"][i - 126 : i + 1],
                c["GLD"][i - 126 : i + 1],
            )
            for g in START:
                if day < str(START[g] - 1) + "-12-01":
                    continue
                for v in (1, 2):
                    self.rankings[i, g, v] = ranks(x, g, v)
        bull = False
        self.old = {}
        for i in range(199, len(self.dates)):
            p = c["SPY"][i]
            m = c["SPY"][i - 199 : i + 1].mean()
            if p > m * 1.01:
                bull = True
            elif p <= m * 0.99:
                bull = False
            self.old[i] = (
                bool(bull),
                bool(c["IEF"][i] > c["IEF"][i - 99 : i + 1].mean()),
            )
        assert all(self.old[i][0] == r["J"] for i, r in self.signals.items())
        return self

    def evidence(self, folder):
        folder = Path(folder)
        folder.mkdir(exist_ok=True, parents=True)
        self.coverage.to_csv(folder / "coverage.csv", index=False)
        # A digest is portable evidence without distributing vendors' quote files.
        audit = []
        for (i, g, v), ranking in sorted(self.rankings.items()):
            z = self.signals[i]
            audit.append(
                [
                    self.dates[i],
                    g,
                    v,
                    len(ranking),
                    int(z["J"]),
                    int(z["T"]),
                    hashlib.sha256(",".join(ranking).encode()).hexdigest(),
                ]
            )
        pd.DataFrame(
            audit, columns="signal group score ranked J T ranking_sha256".split()
        ).to_csv(folder / "rank_audit.csv", index=False)


if __name__ == "__main__":
    p = Prices(TRAIN_END).prepare()
    print(p.f.shape, p.f[["accel", "breadth"]].notna().sum())
    print(p.coverage.sum(numeric_only=True))
    p.evidence(OUT / "training")
