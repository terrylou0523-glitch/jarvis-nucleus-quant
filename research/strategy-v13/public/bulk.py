"""Retrieve a consistent copy of the official SEC submissions archive with resumable byte ranges."""

import hashlib
import json
import os
import time
from pathlib import Path

import httpx
from indexprobe import ua, url

HERE = Path(__file__).resolve().parents[1]
D = HERE / "in"
FILE = Path(os.getenv("EDGAR_SUBMISSIONS", "/dev/shm/v13/submissions.zip"))


def download():
    with httpx.Client(
        headers={"User-Agent": ua, "Accept-Encoding": "identity"},
        timeout=90,
        follow_redirects=True,
    ) as c:
        h = c.head(url)
        h.raise_for_status()
        n = int(h.headers["content-length"])
        stamp = h.headers["last-modified"]
        meta = {"url": url, "size": n, "last_modified": stamp}
        desc = D / "sec_bulk.json"
        if desc.exists():
            m = json.loads(desc.read_text())
            assert all(m[k] == v for k, v in meta.items()), "archive changed"
        else:
            desc.write_text(json.dumps(meta))
        pos = FILE.stat().st_size if FILE.exists() else 0
        assert (
            n - pos + 32 * 1024**2
            < os.statvfs(FILE.parent).f_bavail * os.statvfs(FILE.parent).f_frsize
        )
        with FILE.open("ab") as f:
            step = 32 * 1024**2
            while pos < n:
                end = min(n - 1, pos + step - 1)
                time.sleep(0.61)
                try:
                    with c.stream(
                        "GET", url, headers={"Range": f"bytes={pos}-{end}"}
                    ) as r:
                        if r.status_code in (403, 429):
                            raise SystemExit(
                                f"Respect server pause, status {r.status_code}"
                            )
                        if r.status_code in (500, 502, 503, 504) and step > 1024**2:
                            step //= 2
                            continue
                        assert (
                            r.status_code == 206
                            and r.headers.get("Content-Range")
                            == f"bytes {pos}-{end}/{n}"
                            and r.headers.get("Last-Modified") == stamp
                        ), (r.status_code, r.headers.get("Content-Range"))
                        data = r.read()
                        assert len(data) == end - pos + 1
                        if pos == 0:
                            assert data.startswith(b"PK")
                        f.write(data)
                        f.flush()
                        pos = end + 1
                        print(pos, n, round(pos / n * 100, 1), flush=True)
                except httpx.TransportError:
                    if step <= 1024**2:
                        raise
                    step //= 2
        assert FILE.stat().st_size == n
        with FILE.open("rb") as f:
            meta["sha256"] = hashlib.file_digest(f, "sha256").hexdigest()
        desc.write_text(json.dumps(meta, indent=2) + "\n")
        print(meta)


if __name__ == "__main__":
    download()
