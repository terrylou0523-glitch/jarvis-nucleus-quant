from datetime import date

import pandas as pd
from edgar13 import FILE, members, unpack
from links13 import D


def get(jobs):
    raw = []
    with FILE.open("rb") as f:
        for x in members(f):
            token = x[1][3:13]
            if not token.isdigit() or int(token) not in jobs:
                continue
            cik = int(token)
            info = unpack(x)
            obj = info["filings"]["recent"] if "filings" in info else info
            for name, when in jobs[cik]:
                for i, kind in enumerate(obj["form"]):
                    if kind not in (
                        "8-K",
                        "8-K/A",
                        "15-12B",
                        "425",
                        "SC 14D9/A",
                        "SC TO-T/A",
                        "SC TO-T",
                    ):
                        continue
                    t = date.fromisoformat(obj["filingDate"][i])
                    d = (t - when).days
                    if -5 <= d <= 22:
                        raw.append(
                            dict(
                                asset=name,
                                cik=cik,
                                day=t,
                                form=kind,
                                document=obj["primaryDocument"][i],
                                content=obj["items"][i],
                                file=str(cik) + "/" + obj["accessionNumber"][i],
                            )
                        )
    return pd.DataFrame(raw).sort_values(["asset", "day"])


if __name__ == "__main__":
    source = pd.read_csv(D / "need.csv").drop_duplicates("cik")
    jobs = {}
    for r in source.itertuples():
        jobs.setdefault(r.cik, []).append((r.asset, date.fromisoformat(r.last_session)))
    z = get(jobs)
    z.to_csv(D / "documents.csv", index=False)
    print(
        z[z.form == "8-K"][["asset", "day", "content", "file"]].to_string(
            index=False, max_rows=24
        )
    )
