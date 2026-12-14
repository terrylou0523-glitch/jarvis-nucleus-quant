"""Select the filing's broad stock schedule, reconcile equities in thousands, retain report order."""

import re

import pandas as pd
from organize import D, load


def sections(t):
    data = [
        (i, j, " ".join(v))
        for i, tab in enumerate(load(t))
        for j, v in enumerate(tab)
        if v
    ]
    norm = [r[2].lower().replace(" ", "")[:86] for r in data]
    begin = [
        j
        for j, w in enumerate(norm)
        if "commonstock" in w and "%" in w and "totalcommonstock" not in w
    ]
    end = [j for j, w in enumerate(norm) if "totalcommonstock" in w]
    choices = []
    for k, b in enumerate(begin):
        tail = begin[k + 1] if k + 1 < len(begin) else len(norm)
        ends = [j for j in end if b < j < tail]
        if not ends:
            continue
        e = ends[0]
        if e - b < 2400:
            continue
        stock = sum("microsoftcorp" in n for n in norm[b:e])
        if stock:
            choices.append((b, e))
    if len(choices) != 1:
        raise ValueError((t.asof, choices, begin, end))
    start, finish = choices[0]
    cost = " ".join([data[i][2] for i in range(finish, finish + 2)])
    values = re.findall(r"[0-9]{1,3}(?:,[0-9]{3}){2,}", cost)
    if len(values) < 1:
        raise ValueError(("total", cost))
    return data[start + 1 : finish], int(values[-1].replace(",", ""))


def extract(r):
    rows, total = sections(r)
    holdings = []
    odd = []
    grouped = 0
    for i, j, s in rows:
        if re.fullmatch(r"(?:June|December) [0-9]{2}, [0-9]{4}", s):
            continue
        if re.search(r"(?i)miscellaneous securities [0-9,]+$", s):
            grouped += int(s.split()[-1].replace(",", ""))
            continue
        m = re.match(r"^(.+?)\s+([0-9][0-9,]*)\s+\$?\s*([0-9][0-9,]*)\s*$", s)
        if m and len(m[1]) > 1 and re.search("[A-Za-z]", m[1]):
            holdings.append(
                dict(
                    asof=r.asof,
                    table=i,
                    item=j,
                    name=m[1],
                    units=int(m[2].replace(",", "")),
                    usd000=int(m[3].replace(",", "")),
                )
            )
        elif (
            re.search(r"\d{1,3},\d{3}", s)
            and len(s) < 180
            and re.search(r"[A-Za-z]", s)
        ):
            odd.append((r.asof, i, j, s))
    df = (
        pd.DataFrame(
            holdings, columns=["asof", "table", "item", "name", "units", "usd000"]
        )
        .sort_values("usd000", ascending=False, kind="stable")
        .reset_index(drop=True)
    )
    df["rank"] = df.index + 1
    df["price"] = df.usd000 * 1000 / df.units
    diff = int(df.usd000.sum()) + grouped - total
    print(
        r.asof,
        rows[0][0],
        rows[-1][0],
        len(rows),
        len(df),
        len(odd),
        total,
        diff,
        round(diff / total * 1e4, 3),
        flush=True,
    )
    return (
        df.head(500),
        odd,
        dict(
            asof=r.asof,
            public=r.public,
            reported=total,
            grouped=grouped,
            edge=int(df.usd000.iloc[499]),
            rows=len(rows),
            stocks=len(df),
            difference=diff,
            top500=int(df.usd000.head(500).sum()),
        ),
    )


def main():
    holdings = []
    issues = []
    checks = []
    for r in pd.read_csv(D / "reports.csv").itertuples():
        try:
            df, odd, check = extract(r)
        except ValueError as e:
            print("ERR", e, flush=True)
            continue
        holdings.append(df)
        issues.extend(odd)
        checks.append(check)
    pd.concat(holdings).to_csv(D / "fund.csv", index=False)
    pd.DataFrame(issues, columns=["asof", "i", "j", "text"]).to_csv(
        D / "issues.csv", index=False
    )
    pd.DataFrame(checks).to_csv(D / "check.csv", index=False)


if __name__ == "__main__":
    main()
