"""Keep an optional, compact index for resolving corporate events across broader universes."""

import csv
import gzip

from edgar13 import FILE, D, keep_ci, members, unpack


def notices():
    issuers = keep_ci()
    count = 0
    with (
        FILE.open("rb") as f,
        gzip.open(D / "notices.csv.gz", "wt", compresslevel=3, newline="") as target,
    ):
        out = csv.writer(target)
        out.writerow(["cik", "day", "form", "document", "content", "file"])
        for x in members(f):
            s = x[1][3:13]
            if not s.isdigit() or int(s) not in issuers:
                continue
            cik = int(s)
            r = unpack(x)
            obj = r["filings"]["recent"] if "filings" in r else r
            for i, kind in enumerate(obj["form"]):
                if kind not in (
                    "8-K",
                    "8-K/A",
                    "6-K",
                    "15-12B",
                    "15-12G",
                    "25",
                    "25-NSE",
                    "SC 14D9/A",
                    "SC TO-T/A",
                    "SC TO-T",
                    "DEFM14A",
                    "S-4",
                    "424B3",
                    "425",
                    "DEFA14A",
                    "PREM14A",
                ):
                    continue
                d = obj["filingDate"][i]
                if not "1994-01-01" <= d <= "2026-12-11":
                    continue
                tags = obj["items"][i] or ""
                if (
                    kind == "8-K"
                    and d > "2005-01-01"
                    and all(
                        k not in tags
                        for k in [
                            "1.01",
                            "1.02",
                            "1.03",
                            "2.01",
                            "3.01",
                            "3.03",
                            "5.01",
                            "8.01",
                            "7.01",
                        ]
                    )
                ):
                    continue
                out.writerow(
                    (
                        cik,
                        d,
                        kind,
                        obj["primaryDocument"][i],
                        tags,
                        str(cik) + "/" + obj["accessionNumber"][i],
                    )
                )
                count += 1
    print(count)


if __name__ == "__main__":
    notices()
