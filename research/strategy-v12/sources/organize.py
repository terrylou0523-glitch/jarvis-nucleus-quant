"""Extract textual table rows and financial tables for completeness checks."""

import gzip
import json

from lxml import html
from sec12 import D


def parse(file):
    a = html.fromstring(gzip.decompress(file.read_bytes()))

    def text(x):
        return " ".join(x.text_content().split())

    tabs = []
    for tab in a.xpath("//table"):
        rows = []
        for tr in tab.xpath("tr|./tbody/tr|./thead/tr|./tfoot/tr"):
            parts = [v for cell in tr.xpath("th|td") if (v := text(cell))]
            if parts:
                rows.append(parts)
        tabs.append(rows)
    return tabs


def load(d):
    loc = D / "items"
    loc.mkdir(exist_ok=True)
    path = loc / (d.asof + "_" + d.doc + ".json.gz")
    if not path.is_file():
        cols = parse(D / (d.doc + ".gz"))
        path.write_bytes(
            gzip.compress(
                json.dumps(cols, ensure_ascii=False).encode(), compresslevel=3, mtime=0
            )
        )
    return json.loads(gzip.decompress(path.read_bytes()))
