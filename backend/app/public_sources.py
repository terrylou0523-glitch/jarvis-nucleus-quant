"""Independent closing quotes and issuer filing evidence for the published research."""

import hashlib
import json
import math
import re
from datetime import UTC, date, datetime, timedelta
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import quote
from urllib.request import Request, urlopen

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


def _dollar(value):
    if not isinstance(value, str) or not re.fullmatch(
        r"\$?(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.[0-9]+)?", value
    ):
        raise ValueError("Invalid Nasdaq quote")
    parsed = float(value.replace("$", "").replace(",", ""))
    if not math.isfinite(parsed) or parsed <= 0:
        raise ValueError("Invalid Nasdaq price")
    return parsed


def _daily_price(row, session):
    if not isinstance(row, dict) or row.get("date") != session.strftime("%m/%d/%Y"):
        return None
    low, high, opening, close = (
        _dollar(row[k]) for k in ("low", "high", "open", "close")
    )
    if low <= min(opening, close) <= max(opening, close) <= high:
        return close
    return None


def _published_day(raw, symbol, session):
    data = json.loads(raw)["data"]
    if not isinstance(data, dict) or data.get("symbol") != symbol:
        return None
    matches = [
        row
        for row in data["tradesTable"]["rows"]
        if isinstance(row, dict) and row.get("date") == session.strftime("%m/%d/%Y")
    ]
    if len(matches) != 1 or not _daily_price(matches[0], session):
        return None
    return {k: matches[0][k] for k in ("date", "low", "open", "high", "close")}


def _capture_hash(record):
    raw = json.dumps(record, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(raw).hexdigest()


def exchange_close(symbol, day, *, report_throttle=False):
    """Prefer the dated daily bar and allow an identified same-session close."""
    return _exchange_observation(symbol, day, report_throttle, False)


def exchange_candle(symbol, day):
    """Only a published session with all four prices can confirm an extreme."""
    raw = _exchange_observation(symbol, day, False, True)
    if raw:
        return {k: _dollar(raw[k]) for k in ("open", "high", "low", "close")}
    return None


def _exchange_observation(symbol, day, report_throttle, daily_only):
    from app.market_policy import history_dir
    from app.screen_metadata import session_close

    if not isinstance(symbol, str) or not re.fullmatch(
        r"[A-Z0-9][A-Z0-9.-]{0,22}", symbol
    ):
        return None
    session = date.fromisoformat(day)
    try:
        close_time = session_close(day)
        if close_time > datetime.now(UTC):
            return None
    except ValueError:
        return None
    root = history_dir()
    capture = Path(__file__).parent / "reference" / f"nasdaq-{session:%Y%m%d}.json"
    fallback = None
    if not daily_only and capture.is_file():
        seed = json.loads(capture.read_text())
        fallback = _official_close(seed.get(symbol), day)
        if fallback and not root:
            # Offline replays retain the evidence available at that time.
            return fallback
    start = (session - timedelta(days=4)).isoformat()
    asset_class = "etf" if symbol == "SPY" else "stocks"
    base = f"https://api.nasdaq.com/api/quote/{quote(symbol, safe='')}"
    url = f"{base}/historical?assetclass={asset_class}&fromdate={start}&todate={day}"
    dest = (
        root / "sources" / "nasdaq" / session.isoformat() / f"{symbol}.json"
        if root
        else None
    )
    if dest and dest.is_file():
        try:
            saved = json.loads(dest.read_text())
            if (
                isinstance(saved, dict)
                and saved.pop("record_sha256") == _capture_hash(saved)
                and saved["url"] == url
                and saved["symbol"] == symbol
                and close_time
                <= datetime.fromisoformat(saved["observed"])
                <= datetime.now(UTC)
                and re.fullmatch("[a-f0-9]{64}", saved["sha256"])
            ):
                cached = _daily_price(saved["row"], session)
                if cached:
                    return saved["row"] if daily_only else cached
        except (KeyError, TypeError, ValueError, OSError):
            pass
    try:
        raw = download(url, 150000)
        row = _published_day(raw, symbol, session)
        if row:
            if dest:
                evidence = {
                    "url": url,
                    "symbol": symbol,
                    "row": row,
                    "observed": datetime.now(UTC).isoformat(),
                    "sha256": hashlib.sha256(raw).hexdigest(),
                }
                evidence["record_sha256"] = _capture_hash(evidence)
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_text(json.dumps(evidence, sort_keys=True))
            return row if daily_only else _daily_price(row, session)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        if getattr(exc, "code", None) in (403, 429):
            if report_throttle and not fallback:
                raise
            return fallback
    if fallback or daily_only:
        return fallback
    try:
        data = json.loads(download(f"{base}/info?assetclass={asset_class}", 150000))[
            "data"
        ]
        if isinstance(data, dict) and data.get("symbol") == symbol:
            return _official_close(data["secondaryData"], day)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        if report_throttle and getattr(exc, "code", None) in (403, 429):
            raise
    return None


def _official_close(data, day):
    from app.screen_metadata import ET, session_close

    if not isinstance(data, dict):
        return None
    try:
        local = session_close(day).astimezone(ET)
        expected = local.strftime("Closed at %b %-d, %Y %-I:%M %p ET")
        if data.get("lastTradeTimestamp") == expected:
            return _dollar(data["lastSalePrice"])
    except (ValueError, KeyError, TypeError):
        pass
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
