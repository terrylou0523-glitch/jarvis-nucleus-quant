"""Read-only P10 universe and price inputs, independent of the regular stock screen.

Monthly capitalization is a proxy. A reporting company can have several listed
classes and the quote service can report company-level cap for each one.
"""

from __future__ import annotations

import gzip
import hashlib
import io
import json
import math
import re
import time
import zlib
from collections import Counter
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from app.data_services import limited
from app.p10 import CAP_LIMIT
from app.public_sources import download

ET = ZoneInfo("America/New_York")
REFERENCE = Path(__file__).parent / "reference" / "p10-issuers-20261211.json.gz"
INVALID = re.compile(
    r"\b(?:preferred|preference|debentures?|notes?|warrants?|rights?|units?|preferreds?|depositary|depository|adr|ads|subordinated|bond|etf|etn|acquisition corp|acquisition company)\b|\d+(?:\.\d+)?%",
    re.IGNORECASE,
)
SYMBOL = re.compile(r"[A-Z][A-Z0-9]{0,7}(?:-[A-Z0-9]{1,3})?")


def positive(n):
    return type(n) in (int, float) and math.isfinite(n) and n > 0


def write_cache(dest, record):
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(".tmp")
    tmp.write_bytes(
        gzip.compress(
            json.dumps(record, separators=(",", ":"), allow_nan=False).encode(), mtime=0
        )
    )
    tmp.replace(dest)


def read_cache(dest):
    if not dest or not dest.is_file():
        return {}
    try:
        with gzip.open(dest, "rt") as f:
            return json.load(f)
    except (OSError, EOFError, ValueError, zlib.error):
        return {}


def parse_master(data):
    """Keep only EDGAR form dates and numeric issuer IDs. No future disclosures."""
    rows = {}
    with gzip.GzipFile(fileobj=io.BytesIO(data)) as f:
        for raw in f:
            parts = raw.rstrip().split(b"|")
            if len(parts) != 5 or parts[2] not in (b"10-Q", b"10-K", b"20-F", b"40-F"):
                continue
            cik, form, stamp = parts[0].decode(), parts[2].decode(), parts[3].decode()
            if cik.isdecimal() and date.fromisoformat(stamp).isoformat() == stamp:
                rows.setdefault(str(int(cik)), []).append([stamp, form])
    return rows


def filing_quarters(day):
    """Newest first, include the full 185-day disclosure window."""
    d = date.fromisoformat(day)
    quarter = d.year * 4 + (d.month - 1) // 3
    for k in range(quarter, quarter - 4, -1):
        year, q = divmod(k, 4)
        q += 1
        end = date(year + (q == 4), q * 3 % 12 + 1, 1)
        if end > d - timedelta(days=185):
            yield year, q, end


def reporting(day, cache, download_file=download):
    """Refresh EDGAR one quarter at a time. Reuse completed quarters and same-day captures."""
    earliest = (date.fromisoformat(day) - timedelta(days=185)).isoformat()
    recent = {}
    details = []
    failed = False
    for year, q, end in filing_quarters(day):
        dest = cache / f"issuers-{year}q{q}.json.gz" if cache else None
        block = read_cache(dest)
        if not failed and not (
            block
            and (
                block["checked"] == day
                or block["checked"] >= (end + timedelta(days=2)).isoformat()
            )
        ):
            try:
                url = f"https://www.sec.gov/Archives/edgar/full-index/{year}/QTR{q}/master.gz"
                raw = download_file(url, 12_000_000)
                dates = parse_master(raw)
                if len(dates) < len(block.get("dates", {})):
                    raise ValueError("Truncated SEC index")
                block = {
                    "checked": day,
                    "dates": dates,
                    "sha256": hashlib.sha256(raw).hexdigest(),
                }
                if dest:
                    write_cache(dest, block)
            except (ValueError, EOFError, OSError) as exc:
                failed = getattr(exc, "code", 0) in (403, 429)
        checked = block.get("checked")
        current = bool(
            checked
            and checked <= day
            and (checked == day or checked >= (end + timedelta(days=2)).isoformat())
        )
        details.append(
            {
                "quarter": f"{year}Q{q}",
                "checked": checked,
                "sha256": block.get("sha256"),
                "current": current,
            }
        )
        for cik, items in block.get("dates", {}).items():
            for stamp, form in items:
                if earliest <= stamp < day and stamp > recent.get(cik, ("", ""))[0]:
                    recent[cik] = (stamp, form)
    return {
        cik: stamp for cik, (stamp, form) in recent.items() if form in ("10-K", "10-Q")
    }, details


def issuer_inputs(day, ciks, dates, registry, ref=REFERENCE, *, preview_only=False):
    """Keep a preview during an EDGAR outage. Never certify the dated fallback."""
    if (
        not preview_only
        and ciks
        and dates
        and registry
        and all(r.get("current", bool(r.get("checked"))) for r in registry)
    ):
        return ciks, dates, registry
    records = [*registry, {"checked": None, "current": False}]
    raw = read_cache(ref)
    if (
        not raw
        or not 0
        <= (date.fromisoformat(day) - date.fromisoformat(raw["day"])).days
        <= 30
    ):
        return ciks, dates, records
    records[-1].update(reference=raw["day"], sha256=raw["sha256"])
    earliest = (date.fromisoformat(day) - timedelta(days=185)).isoformat()
    stale = {k: d for k, d in raw["dates"].items() if earliest <= d < day}
    return ciks or raw["issuers"], {**stale, **dates}, records


def valid_quote(row, day):
    stamp = row.get("quote_time")
    return bool(
        positive(stamp)
        and stamp <= 4102444800
        and datetime.fromtimestamp(stamp, ET).date().isoformat() == day
        and row.get("currency") == "USD"
        and positive(row.get("price"))
    )


def universe(audit, ciks, dates, *, excluded_by_reason=None):
    """Revisit every exchange decision, including names rejected by the main model."""
    rows = audit.get("decisions") or {}
    day = audit["quote_reference_session"]
    eligible = []
    unpriced = []
    missing_ids = 0

    def exclude(t, reason):
        if excluded_by_reason is not None:
            excluded_by_reason.setdefault(reason, []).append(t)

    for ticker, row in rows.items():
        listing = row.get("listing") or {}
        if not row.get("in_directory") or not listing or not SYMBOL.fullmatch(ticker):
            exclude(ticker, "DIRECTORY")
            continue
        if "$" in listing.get("listing_symbol", "") or INVALID.search(
            listing.get("name", "")
        ):
            exclude(ticker, "TYPE")
            continue
        cik = str(ciks.get(ticker) or "").lstrip("0")
        if not cik:
            missing_ids += 1
            exclude(ticker, "ISSUER")
            continue
        if cik not in dates or not dates[cik] < day:
            exclude(ticker, "REPORT")
            continue
        if not valid_quote(row, day) or not positive(row.get("market_cap")):
            unpriced.append(ticker)
            exclude(ticker, "UNPRICED")
            continue
        eligible.append((ticker, cik, row["market_cap"], row["price"]))
    eligible.sort(key=lambda r: (-r[2], r[0]))
    if excluded_by_reason is not None:
        excluded_by_reason["SIZE"] = [r[0] for r in eligible[CAP_LIMIT:]]
    total = len(eligible) + len(unpriced)
    return eligible[:CAP_LIMIT], {
        "inspected": len(rows),
        "domestic": total,
        "priced": len(eligible),
        "missing_cap": len(unpriced),
        "missing_ids": missing_ids,
        "excluded": sorted(unpriced),
        "cap_floor": eligible[CAP_LIMIT - 1][2] if len(eligible) >= CAP_LIMIT else None,
        "digest": hashlib.sha256(
            json.dumps(eligible[:CAP_LIMIT], separators=(",", ":")).encode()
        ).hexdigest(),
    }


def db_prices(conn, names, days, ingest):
    """Only use observed, dividend-adjusted bars for the same completed close."""
    by = {}
    allowed = (
        set(names)
        - set(ingest.get("supplements", {}))
        - set(ingest.get("quote_holds", {}))
    )
    allowed = {t for t in allowed if ingest.get("quote_dates", {}).get(t) == days[-1]}
    if not allowed:
        return by
    params = ",".join("?" for t in allowed)
    for ticker, d, raw, adj, vol in conn.execute(
        f"""SELECT ticker, trade_date, close_price, adj_close, volume
        FROM daily_market_data WHERE trade_date BETWEEN ? AND ? AND ticker IN ({params})
        ORDER BY ticker, trade_date""",
        (days[0], days[-1], *sorted(allowed)),
    ):
        if positive(raw) and positive(adj) and positive(vol):
            by.setdefault(ticker, {})[d] = [raw, adj]
    # Public quote reconciliation scales the last SQL close and adjusted close
    # together. A single replacement inside the original vendor's return series
    # can reverse close rankings. Recover only an explicitly retained source
    # pair and require that it explains the full adjustment. Otherwise retrieve
    # the complete series from the daily data service, subject to its limits.
    for ticker, official in ingest.get("official", {}).items():
        bars = by.get(ticker, {})
        last = bars.get(days[-1])
        quoted = ingest.get("provider_prices", {}).get(ticker)
        if not last or official == quoted:
            continue
        original = ingest.get("provider_closes", {}).get(ticker)
        if (
            not positive(official)
            or not positive(quoted)
            or last[0] != official
            or not isinstance(original, (tuple, list))
            or len(original) != 2
            or original[0] != quoted
            or not positive(original[1])
            or not math.isclose(last[1], original[1] * official / quoted, rel_tol=1e-10)
        ):
            by.pop(ticker, None)
        else:
            bars[days[-1]] = list(original)
    return by


def chart(ticker, day, *, candle_sink=None):
    import yfinance as yf

    # A required prior close cannot be reconstructed from intraday bars.
    end = (date.fromisoformat(day) + timedelta(days=1)).isoformat()
    start = (date.fromisoformat(day) - timedelta(days=775)).isoformat()
    handle = yf.Ticker(ticker)
    data = handle.history(
        start=start,
        end=end,
        auto_adjust=False,
        actions=False,
        raise_errors=True,
        timeout=10,
    )
    if data.empty or "Adj Close" not in data or not data.index.is_unique:
        return {}
    from app.daily_close import complete_close
    data = complete_close(data, day, handle.history, ticker)
    if candle_sink is not None and ticker != "^GSPC":
        from app.wyckoff_watch import capture

        candle_sink[ticker] = capture(data)
    rows = {}
    for index, raw, adj, volume in zip(
        data.index, data.Close, data["Adj Close"], data.Volume
    ):
        d = index.date().isoformat()
        if (
            d <= day
            and (ticker == "^GSPC" or positive(volume))
            and positive(raw)
            and positive(adj)
        ):
            rows[d] = [float(raw), float(adj)]
    return rows


def acquire(conn, needed, days, ingest, cache, get_chart=chart):
    """An optional data failure must never delay the primary scan indefinitely.
    Reuse private per-session bars across retries. Stop at the first new throttle.
    """
    day = days[-1]
    db = db_prices(conn, set(needed) - {"^GSPC"}, days, ingest)
    stats = Counter()
    service = ingest.get("service_report", {}).get("services", {}).get("Yahoo", {})
    throttle = bool(service.get("limited", 0))
    cutoff = time.monotonic() + 240
    rows = {}
    candle_sink = ingest.get("wyckoff_extra")
    directory = cache / "quotes" / day if cache else None
    if directory:
        for folder in directory.parent.glob("????-??-??"):
            if not folder.is_symlink() and folder.is_dir() and folder.name < days[-6]:
                for old in folder.glob("*.json.gz"):
                    if re.fullmatch(r"[0-9a-f]{64}\.json\.gz", old.name):
                        old.unlink()
    for t in dict.fromkeys(needed):
        if t in ingest.get("quote_holds", {}):
            stats["held"] += 1
            continue
        if t == "^GSPC":
            # Loaded in the macro batch before the heavy per-stock requests.
            # Never use SPY as an index substitute or a previous-session close.
            levels = ingest.get("p10_index") or {}
            if len(days) >= 200 and all(positive(levels.get(d)) for d in days[-200:]):
                rows[t] = {
                    d: [levels[d], levels[d]] for d in days if positive(levels.get(d))
                }
                stats["macro_index"] += 1
                continue
        if t in db and day in db[t] and len(db[t]) >= 253:
            rows[t] = db[t]
            stats["reused"] += 1
            continue
        dest = (
            directory / (hashlib.sha256(t.encode()).hexdigest() + ".json.gz")
            if directory
            else None
        )
        data = read_cache(dest)
        if data.get("ticker") == t and day in data.get("prices", {}):
            rows[t] = data["prices"]
            if candle_sink is not None and data.get("candles"):
                candle_sink[t] = data["candles"]
            stats["cached"] += 1
            continue
        if throttle or time.monotonic() >= cutoff:
            stats["deferred"] += 1
            continue
        try:
            stats["requests"] += 1
            started = time.monotonic()
            if get_chart is chart and candle_sink is not None:
                prices = get_chart(t, day, candle_sink=candle_sink)
            else:
                prices = get_chart(t, day)
            if day not in prices:
                stats["absent"] += 1
                continue
            rows[t] = prices
            if dest:
                payload = {"ticker": t, "prices": prices}
                if candle_sink is not None and candle_sink.get(t):
                    payload["candles"] = candle_sink[t]
                write_cache(dest, payload)
        except Exception as exc:  # noqa: BLE001 - provider-specific errors must not stop other names.
            stats["failed"] += 1
            throttle = (
                limited(type(exc).__name__)
                or limited(exc)
                or getattr(exc, "code", 0) == 429
            )
        finally:
            if get_chart is chart:
                time.sleep(max(0.0, 0.35 - (time.monotonic() - started)))
    if service:
        service["used"] = service.get("used", 0) + stats["requests"]
        service["limited"] = max(service.get("limited", 0), int(throttle))
        service["ok"] = (
            service.get("ok", 0) + stats["requests"] - stats["failed"] - stats["absent"]
        )
        service["failed"] = service.get("failed", 0) + stats["failed"] + stats["absent"]
    return rows, dict(**stats, limited=throttle)
