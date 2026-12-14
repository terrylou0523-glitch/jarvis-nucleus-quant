import hashlib
import html
import json
import re
import sys
import time
from pathlib import Path

import httpx


def acquire(key, file):
    url = "https://www.sec.gov/Archives/" + file
    dest = Path("docs") / (key + ".txt")
    if not dest.exists():
        time.sleep(0.8)
        r = httpx.get(
            url,
            headers={
                "User-Agent": "Jarvis Equity Research contact github.com/terrylou0523-glitch/jarvis-nucleus-quant"
            },
            follow_redirects=True,
            timeout=42,
        )
        if r.status_code in (429, 403):
            raise SystemExit("pause requests")
        if r.status_code != 200:
            print(key, r.status_code, flush=True)
            return
        raw = r.content
        parts = raw.decode("utf-8", errors="replace").split("</DOCUMENT>")
        docs = []
        for s in parts[:7]:
            s = re.sub(r"(?is)<(style|script|ix:header).*?</\1>", " ", s)
            s = " ".join(html.unescape(re.sub(r"<[^>]+>", " ", s)).split())
            docs.append(s)
        dest.write_text("\n".join(docs))
        date = re.search(r"FILED AS OF DATE:\s*(\d{8})", docs[0])[1]
        (dest.with_suffix(".json")).write_text(
            json.dumps([url, date, len(raw), hashlib.sha256(raw).hexdigest()])
        )
    body = dest.read_text()
    print(
        key,
        len(body),
        re.findall(
            r"(?i).{35}(?:[\$]\s*[0-9]{2,3}\b|into the right to receive|with the right to receive).{70}",
            body,
        )[:2],
        flush=True,
    )


if __name__ == "__main__":
    for i in sys.argv[1:]:
        k, f = i.split("=")
        acquire(k, "edgar/data/" + f + ".txt")
