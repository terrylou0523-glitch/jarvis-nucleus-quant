"""Independent closing quotes and issuer filing evidence for the published research."""

from datetime import date, timedelta
from html.parser import HTMLParser
import json
import re
from pathlib import Path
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


def exchange_close(symbol, day, *, report_throttle=False):
    session = date.fromisoformat(day)
    capture = Path(__file__).parent / "reference" / f"nasdaq-{session:%Y%m%d}.json"
    if capture.is_file():
        seed = json.loads(capture.read_text())
        if symbol in seed:
            close = _official_close(seed[symbol], day)
            if close:
                return close
    start = (session - timedelta(days=4)).isoformat()
    asset_class = "etf" if symbol == "SPY" else "stocks"
    url = f"https://api.nasdaq.com/api/quote/{quote(symbol, safe='')}/historical?assetclass={asset_class}&fromdate={start}&todate={day}"
    try:
        rows = json.loads(download(url, 150000))["data"]["tradesTable"]["rows"]
        target = date.fromisoformat(day).strftime("%m/%d/%Y")
        return next(
            float(r["close"].replace("$", "").replace(",", ""))
            for r in rows
            if r["date"] == target
        )
    except (OSError, ValueError, KeyError, TypeError, StopIteration) as exc:
        if getattr(exc, "code", None) in (403, 429):
            if report_throttle:
                raise
            return None
    try:
        info=json.loads(download(f"https://api.nasdaq.com/api/quote/{quote(symbol,safe='')}/info?assetclass={asset_class}",150000))
        return _official_close(info["data"]["secondaryData"],day)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        if report_throttle and getattr(exc, "code", None) in (403, 429):
            raise
        return None


def _official_close(data,day):
    stamp=date.fromisoformat(day).strftime("Closed at %b %-d, %Y ")
    if data and data.get("lastTradeTimestamp","").startswith(stamp):
        value=float(data["lastSalePrice"].replace("$","").replace(",",""))
        if value>0:return value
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


def research_candidates(rows, index, as_of, limit=3, visited=None):
    """Bound public work per report. No portfolio or identity data enters this queue."""
    from app.market_policy import FOCUS
    choices = [r for r in rows if re.fullmatch(r"[A-Z][A-Z0-9.-]{0,13}",r["ticker"]) and r["ticker"] not in FOCUS
               and r.get("gate_status") in ("PASS", "SECTOR_ROUTED")
               and r.get("quote_date") == as_of
               and index.get(r["ticker"], {}).get("checked") == as_of
               and str(index[r["ticker"]].get("cik", "")).isdigit()]
    choices.sort(key=lambda r: (-(r.get("resonance_score") or 0), r["ticker"]))
    if visited is not None and len(choices)>limit:
        # Keep a leader and rotate the remaining slots. Multiple retries on one day
        # reuse the same allocation and cannot run up the AI bill.
        choices=choices[:1]+sorted(choices[1:],key=lambda r:visited.get(r["ticker"],""))
    return {r["ticker"]: index[r["ticker"]]["cik"] for r in choices[:limit]}


def filing_evidence(ticker, as_of, issuer=None):
    from app.filing_index import pace
    cik = {"AAPL": "0000320193", "NVDA": "0001045810", "KLAC": "0000319201"}.get(ticker,issuer)
    if not str(cik).isdigit():
        return []
    cik = str(cik).zfill(10)
    docs = []
    try:
        pace()
        submission = json.loads(
            download(f"https://data.sec.gov/submissions/CIK{cik}.json", 6000000)
        )
        if issuer and ticker not in submission.get("tickers", []):
            return []
        recent = submission["filings"]["recent"]
        release = earnings_release(recent, cik, as_of)
        for form, day, accession, doc, period in zip(
            *(
                recent[k]
                for k in (
                    "form",
                    "filingDate",
                    "accessionNumber",
                    "primaryDocument",
                    "reportDate",
                )
            )
        ):
            if form not in {"10-K", "10-Q"} or day > as_of:
                continue
            url = f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{accession.replace('-', '')}/{quote(doc)}"
            item = dict(form=form, date=day, period=period, url=url, excerpt=None)
            if release and not docs and release["date"]>=period:
                item["release"]=release
            docs.append(item)
            try:
                pace()
                parser = FilingText()
                parser.feed(download(url, 18000000).decode("utf-8", "replace"))
                lines = [
                    " ".join(line.split())
                    for line in "".join(parser.parts).splitlines()
                ]
                # Capture specific evidence for both the thesis and its countercase.
                sentences = [s for line in lines for s in re.split(r"(?<=[.!?])\s+", line)
                             if 65 < len(s) < 850]
                excerpts = []
                for pattern in (
                    r"installed base|recurring revenue|subscription|switching costs|network effects|retention rate",
                    r"intellectual property|patents?|proprietary|technology platform|know-how",
                    r"market share|pricing power|accounted for .*revenue|retention|competitive advantage",
                    r"concentration|customer dependence|competitive pressure|competition|substitut|obsolesc",
                ):
                    found = next((s for s in sentences if s not in excerpts and re.search(pattern, s, re.I)), None)
                    if found:
                        excerpts.append(found)
                from app.filing_signals import guidance_excerpt
                guidance=guidance_excerpt("\n".join(lines))
                if guidance:
                    item["outlook"]=guidance
                    if guidance not in excerpts:
                        excerpts.append(guidance)
                item["excerpt"] = "\n".join(excerpts) or None
            except (OSError, ValueError):
                pass
            if len(docs) == 2:
                break
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return docs


def saved_source(out, ticker, day):
    # Publish a dated source record once verified. Exact-day closes never roll forward.
    directory = out / "history" / "sources" / ticker
    seed = Path(__file__).parent / "static" / "research" / "verified-2026-12-10.json"
    seed_data = json.loads(seed.read_text()).get(ticker, {}) if seed.exists() else {}
    paths = sorted(p for p in directory.glob("*.json") if p.stem <= day)
    previous = json.loads(paths[-1].read_text()) if paths else seed_data
    if previous.get("day", "") > day:
        return {}
    return previous


def reconcile_filings(latest, previous, day):
    prior = {r["url"]: r for r in previous if r["date"] <= day}
    if not latest:
        return list(prior.values())[:2]
    return [
        {**r, "excerpt": r.get("excerpt") or prior.get(r["url"], {}).get("excerpt")}
        for r in latest
    ]


def persist_source(out, ticker, day, close, filings):
    if not close and not filings:
        return
    path = out / "history" / "sources" / ticker / (day + ".json")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {"day": day, "nasdaq_close": close, "filings": filings}, ensure_ascii=False
        )
    )

def earnings_release(recent, cik, day):
    """Most recent item 2.02 EX-99.1, restricted to the reporting issuer's EDGAR directory."""
    from app.filing_index import pace
    from app.filing_signals import guidance_excerpt
    for form, filed, items, acc in zip(*(recent.get(k,[]) for k in
                                        ("form","filingDate","items","accessionNumber"))):
        if form!="8-K" or "2.02" not in items or not re.fullmatch(r"[0-9]{10}-[0-9]{2}-[0-9]{6}",acc):
            continue
        if filed>day:
            continue
        if (date.fromisoformat(day)-date.fromisoformat(filed)).days>110:
            break
        root=f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{acc.replace('-', '')}/"
        try:
            pace()
            listing=download(root+acc+"-index.html",1500000).decode("utf-8","replace")
            tr=next(x for x in re.findall(r"<tr[^>]*>(.*?)</tr>",listing,re.I|re.S)
                    if re.search(r">\s*EX-99\.0?1\s*<",x,re.I))
            anchor=re.search(r'href=["\']([^"\']+)["\']',tr,re.I)
            if not anchor:
                return None
            filename=anchor[1].split("/")[-1]
            if not re.fullmatch(r"[A-Za-z0-9_.-]+\.html?",filename,re.I):
                return None
            pace()
            parser=FilingText()
            parser.feed(download(root+filename,8000000).decode("utf-8","replace"))
            excerpt=guidance_excerpt(" ".join("".join(parser.parts).split()))
            if excerpt:
                return dict(date=filed,form="8-K EX-99.1",url=root+filename,excerpt=excerpt)
        except (OSError,ValueError,StopIteration,TypeError):
            pass
        break
    return None
