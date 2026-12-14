import hashlib

import pandas as pd
from sec12 import D, get, reports

x = reports()
x = (
    x[
        (x.form.ne("NPORT-EX") | x.reportDate.eq("2019-03-31"))
        & ~x.primaryDocument.isin(["indexfund98.htm"])
        & (x.reportDate >= "2004-09-30")
        & (x.reportDate <= "2019-06-30")
    ]
    .sort_values(["reportDate", "size"], ascending=(True, False))
    .drop_duplicates("reportDate")
)
a = []
for i, r in enumerate(x.itertuples()):
    try:
        raw = get(r.url, r.accessionNumber)
    except Exception as e:
        print("miss", e, flush=True)
        if "429" in str(e) or "403" in str(e):
            raise
        continue
    print(i, r.reportDate, r.filingDate, len(raw), r.primaryDocument, flush=True)
    a.append(
        dict(
            asof=r.reportDate,
            public=r.filingDate,
            form=r.form,
            doc=r.accessionNumber,
            url=r.url,
            sha256=hashlib.sha256(raw).hexdigest(),
        )
    )
    pd.DataFrame(a).to_csv(D / "reports.csv", index=False)
print(
    "missing",
    set(pd.date_range("2004-09-30", "2019-06-30", freq="QE").strftime("%Y-%m-%d"))
    - set(x.reportDate),
)
