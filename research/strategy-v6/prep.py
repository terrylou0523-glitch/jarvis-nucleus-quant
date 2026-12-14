"""As-of S&P 500 member intervals and supplemental reference universe."""

from pathlib import Path

import pandas as pd

d = Path("in")
member = pd.read_csv(d / "sp500_ticker_start_end.csv")
member["ticker"] = member.ticker.str.replace(".", "-", regex=False)
updates = pd.read_html("discover/wiki1.dat")[0].iloc[:9, [0, 1, 3]]
updates.columns = ["day", "added", "deleted"]
updates["day"] = pd.to_datetime(updates.day).dt.strftime("%Y-%m-%d")
# OKTA effective date per current components page.
updates.loc[updates.added == "OKTA", "day"] = "2026-11-04"
for k, a, b in updates.iloc[::-1].values:
    if pd.notna(b):
        mask = (member.ticker == b) & member.end_date.isna()
        assert mask.sum() == 1
        member.loc[mask, "end_date"] = k
    if pd.notna(a):
        member.loc[len(member)] = [a, k, None]
x = pd.read_html("in/wiki.html")[0]
x.Symbol = x.Symbol.str.replace(".", "-", regex=False)
x.to_csv(d / "terminal.csv", index=False)
assert set(member[member.end_date.isna()].ticker) - set(x.Symbol) == {"PSKY"}
assert set(x.Symbol) - set(member[member.end_date.isna()].ticker) == {"SKYD"}
member.to_csv(d / "membership.csv", index=False)
ext = pd.concat(
    [pd.read_csv(f"discover/u_history_{i}.csv.dat") for i in ["sp500", "nasdaq100"]]
)
syms = set(
    ext.loc[ext.opt_out.fillna("9999") > "2006-01-01", "symbol"].str.replace(
        ".", "-", regex=False
    )
)
pd.DataFrame(
    {
        "ticker": sorted(
            syms - set(member.ticker)
            | {"SKYD", "TFC", "TT", "COR", "FI", "META", "FISV"}
        )
    }
).to_csv(d / "extra.csv", index=False)
