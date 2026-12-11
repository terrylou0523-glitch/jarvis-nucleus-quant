"""Independent closing quotes and issuer filing evidence for the published research."""

from datetime import date, timedelta
from html.parser import HTMLParser
import json
import re
from urllib.request import Request, urlopen
from urllib.parse import quote

AGENT = (
    "Jarvis Equity Research contact github.com/terrylou0523-glitch/jarvis-nucleus-quant"
)


def download(url, limit):
    with urlopen(
        Request(url, headers={"User-Agent": AGENT, "Accept": "*/*"}), timeout=10
    ) as response:
        data = response.read(limit + 1)
        if len(data) > limit:
            raise ValueError("Source document exceeds size limit")
        return data


def exchange_close(symbol, day):
    start = (date.fromisoformat(day) - timedelta(days=4)).isoformat()
    url = f"https://api.nasdaq.com/api/quote/{quote(symbol, safe='')}/historical?assetclass=stocks&fromdate={start}&todate={day}"
    try:
        rows = json.loads(download(url, 150000))["data"]["tradesTable"]["rows"]
        target = date.fromisoformat(day).strftime("%m/%d/%Y")
        return next(
            float(r["close"].replace("$", "").replace(",", ""))
            for r in rows
            if r["date"] == target
        )
    except (OSError, ValueError, KeyError, TypeError, StopIteration):
        return None


class FilingText(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []
        self.hidden = 0

    def handle_starttag(self, tag, attrs):
        if tag in {"style", "script", "ix:header"}:
            self.hidden += 1
        if tag in {"p", "div", "tr"}:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in {"style", "script", "ix:header"}:
            self.hidden = max(0, self.hidden - 1)

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)


def filing_evidence(ticker, as_of):
    cik = {"AAPL": "0000320193", "NVDA": "0001045810", "KLAC": "0000319201"}[ticker]
    docs = []
    try:
        recent = json.loads(
            download(f"https://data.sec.gov/submissions/CIK{cik}.json", 6000000)
        )["filings"]["recent"]
        for form, day, accession, doc in zip(
            *(
                recent[k]
                for k in ("form", "filingDate", "accessionNumber", "primaryDocument")
            )
        ):
            if form not in {"10-K", "10-Q"} or day > as_of:
                continue
            url = f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{accession.replace('-', '')}/{quote(doc)}"
            item = dict(form=form, date=day, url=url, excerpt=None)
            docs.append(item)
            try:
                parser = FilingText()
                parser.feed(download(url, 18000000).decode("utf-8", "replace"))
                lines = [
                    " ".join(line.split())
                    for line in "".join(parser.parts).splitlines()
                ]
                for line in lines:
                    sentences = re.split(r"(?<=[.!?])\s+", line)
                    match = next(
                        (
                            s
                            for s in sentences
                            if 65 < len(s) < 850
                            and re.search(
                                r"concentration|accounted for .*revenue|intellectual property|competitive advantage|switching costs|customer dependence",
                                s,
                                re.I,
                            )
                        ),
                        None,
                    )
                    if match:
                        item["excerpt"] = match
                        break
            except (OSError, ValueError):
                pass
            if len(docs) == 2:
                break
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return docs
