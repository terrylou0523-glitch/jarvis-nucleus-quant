"""Observable monthly share split adjustments, including reverse splits."""

import time

import httpx
from months15 import D


def recent():
    url = "https://www.dolthub.com/api/v1alpha1/post-no-preference/stocks"
    with httpx.Client(timeout=40, follow_redirects=True) as client:
        for m in range(1, 13):
            p = D / f"split26-{m:02d}.json"
            if p.exists():
                continue
            req = (
                f"select * from split where ex_date>='2026-{m:02d}-01' and ex_date<'2026-{m + 1:02d}-01'"
                if m < 12
                else "select * from split where ex_date between '2026-12-01' and '2026-12-11'"
            )
            res = client.get(url, params={"q": req})
            res.raise_for_status()
            data = res.json()
            assert (
                data["query_execution_status"] == "Success" and len(data["rows"]) < 999
            )
            p.write_bytes(res.content)
            print(m, len(data["rows"]), flush=True)
            time.sleep(1.5)


if __name__ == "__main__":
    recent()
