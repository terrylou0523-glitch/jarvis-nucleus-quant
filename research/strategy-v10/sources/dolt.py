"""Small date-specific historical quotes unavailable in the base archive."""

import json
import time
from pathlib import Path

import httpx

root = Path("in/dolt")
root.mkdir(exist_ok=True, parents=True)
manifest = json.loads(Path("sources/queries.json").read_text())
with httpx.Client(timeout=90, follow_redirects=True) as client:
    for name, sql in manifest.items():
        target = root / name
        if target.exists():
            continue
        time.sleep(1.0)
        reply = client.get(
            "https://www.dolthub.com/api/v1alpha1/post-no-preference/stocks",
            params={"q": sql},
        )
        reply.raise_for_status()
        result = reply.json()
        if result["query_execution_status"] != "Success" or len(result["rows"]) >= 998:
            raise RuntimeError(name)
        target.write_bytes(reply.content)
