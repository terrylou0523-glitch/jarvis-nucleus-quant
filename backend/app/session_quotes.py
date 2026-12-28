"""Recover only a completed same-day quote panel. Reapply all selection rules."""

from datetime import datetime, timedelta
import gzip
import json
from zoneinfo import ZoneInfo

from app.market_policy import history_dir
from app.scan_clock import last_close
from app.screen_metadata import regular_session, session_close

ET = ZoneInfo("America/New_York")

FIELDS = {
    "price": "regularMarketPrice",
    "quote_time": "regularMarketTime",
    "market_cap": "marketCap",
    "volume_3m": "averageDailyVolume3Month",
    "sma50": "fiftyDayAverage",
    "sma200": "twoHundredDayAverage",
    "low52": "fiftyTwoWeekLow",
    "high52": "fiftyTwoWeekHigh",
    "pe": "trailingPE",
    "eps": "epsTrailingTwelveMonths",
    "open": "regularMarketOpen",
    "low": "regularMarketDayLow",
    "high": "regularMarketDayHigh",
    "currency": "currency",
    "prev_close": "regularMarketPreviousClose",
    "change_pct": "regularMarketChangePercent",
    "year_pct": "fiftyTwoWeekChangePercent",
}


def recover_quotes(roster, now, *, for_closing_model=False):
    root = history_dir()
    local = now.astimezone(ET)
    if not root or not roster or (not for_closing_model and regular_session(now)):
        return None
    day = last_close(now)
    # Permit overnight Friday retries, not a fresh weekend sweep of stale quotes.
    if local.weekday() >= 5 and now - session_close(day) >= timedelta(days=1):
        return None
    for archive in sorted((root / "scans").glob("*.json.gz"), reverse=True)[:12]:
        with gzip.open(archive, "rt") as stream:
            panel = json.load(stream)
        audit = panel["audit"]
        if (
            panel["date"] != day
            or audit.get("quote_reference_session") != day
            or not audit.get("session_confirmed")
            or audit.get("quote_recovery")
            or audit.get("close_source")
        ):
            continue
        # A partial page, a subset and a list of winners are never an eligible panel.
        records = audit.get("decisions", {})
        if not records or len(records) != audit.get("total_exchange_equities"):
            continue
        if len(roster.keys() & records.keys()) < 0.95 * len(roster):
            continue
        previous = {r["ticker"]: r for r in audit.get("discovered_candidates", [])}
        quotes = {}
        for ticker, item in records.items():
            if ticker not in roster and item.get("in_directory"):
                continue
            quote = {dest: item.get(src) for src, dest in FIELDS.items()}
            quote["symbol"] = ticker
            info = previous.get(ticker, {})
            quote["shortName"] = roster.get(ticker, {}).get("name") or info.get(
                "company_name"
            )
            quote["sector"] = info.get("sector")
            quote["exchange"] = info.get("exchange")
            when = quote["regularMarketTime"]
            if when and datetime.fromtimestamp(when, ET).date().isoformat() == day:
                if (
                    quote["regularMarketChangePercent"] is None
                    and quote["regularMarketPreviousClose"]
                    and quote["regularMarketPrice"]
                ):
                    quote["regularMarketChangePercent"] = 100 * (
                        quote["regularMarketPrice"]
                        / quote["regularMarketPreviousClose"]
                        - 1
                    )
                if quote["fiftyTwoWeekChangePercent"] is None:
                    quote["fiftyTwoWeekChangePercent"] = info.get("chg_52w_pct")
            elif when:
                # Retain the timestamp to distinguish stale quotes from absent ones.
                if datetime.fromtimestamp(when, ET).date().isoformat() > day:
                    continue
            quotes[ticker] = quote
        return quotes, dict(
            day=day,
            archive="history/scans/" + archive.name,
            observed_at=panel["captured_at"],
        )
    return None

# A failed necessary condition settles that route even if another field is absent.
TECH = ('fiftyDayAverage', 'twoHundredDayAverage', 'fiftyTwoWeekLow', 'fiftyTwoWeekHigh')
VALUE = ('trailingPE', 'epsTrailingTwelveMonths')
LIQUID = ('marketCap', 'averageDailyVolume3Month')


def screen_gaps(q):
    """Return a reason only for fields that could still change admission."""
    price = q.get('regularMarketPrice') or 0
    cap, volume = (q.get(k) for k in LIQUID)
    if (cap is not None and cap < 200_000_000) or (
        volume is not None and price * volume < 1_000_000
    ):
        return 'BELOW_LIQUIDITY', []
    missing = [k for k in LIQUID if q.get(k) is None]
    if missing:
        return 'MISSING_LIQUIDITY_DATA', missing
    pe, eps = (q.get(k) for k in VALUE)
    value_out = (eps is not None and eps <= 0) or (pe is not None and not 0 < pe <= 16)
    ma, slow, low, high = (q.get(k) for k in TECH)
    tech_out = ((ma is not None and price <= ma)
                or (ma is not None and slow is not None and ma <= slow)
                or (slow is not None and slow <= 0)
                or (low is not None and (low <= 0 or price < low * 1.25))
                or (high is not None and (high <= 0 or price < high * .75)))
    if not tech_out:
        missing.extend(k for k in TECH if q.get(k) is None)
    if not value_out:
        missing.extend(k for k in VALUE if q.get(k) is None)
    return ('INCOMPLETE_FACTORS' if missing else 'NO_SIGNAL'), missing


def restore_fields(roster, quotes, day, root):
    """Only reuse uncontested fields from the identical exchange print and listing."""
    if not root or not day:
        return {}
    values = {}
    for archive in sorted((root / 'scans').glob('*.json.gz'), reverse=True)[:12]:
        if archive.name[:10] < day:
            break
        try:
            with gzip.open(archive, 'rt') as stream:
                panel = json.load(stream)
        except (OSError, ValueError, EOFError):
            continue
        audit = panel.get('audit', {})
        records = audit.get('decisions', {})
        if (panel.get('date') != day or audit.get('quote_reference_session') != day
                or not audit.get('session_confirmed') or audit.get('quote_recovery')
                or len(records) != audit.get('total_exchange_equities')):
            continue
        for t, old in records.items():
            q = quotes.get(t)
            if (not q or not old.get('quote_time') or not old.get('price') or
                    q.get('regularMarketTime') != old['quote_time'] or
                    datetime.fromtimestamp(old['quote_time'], ET).date().isoformat() != day or
                    q.get('regularMarketPrice') != old['price'] or
                    not old.get('currency') or q.get('currency') != old['currency'] or
                    roster.get(t) != old.get('listing') or old.get('restored_fields')):
                continue
            for src, key in FIELDS.items():
                if key not in TECH + VALUE + LIQUID or q.get(key) is not None:
                    continue
                v = old.get(src)
                if isinstance(v, (int, float)):
                    values.setdefault((t, key), {}).setdefault(v, archive.name)
    restored = {}
    for (t, key), options in values.items():
        if len(options) == 1:
            v, source = next(iter(options.items()))
            quotes[t][key] = v
            restored.setdefault(t, {})[key] = source
    return restored


UNDECIDED = {"MISSING_QUOTE", "STALE_QUOTE", "MISSING_LIQUIDITY_DATA", "INCOMPLETE_FACTORS"}


def repair_order(symbols, root):
    """Rotate after a quota stop. Never use the queue as a universe."""
    previous = {}
    if root:
        try:
            previous = json.loads((root / "screen-retry.json").read_text())
        except (OSError, ValueError):
            pass
    return sorted(symbols, key=lambda t: (previous.get(t, {}).get("last_attempt") or "", t))


def screen_queue(records, root, captured):
    prior = {}
    try:
        prior = json.loads((root / "screen-retry.json").read_text())
    except (OSError, ValueError):
        pass
    queue = {}
    for ticker, record in records.items():
        if record["status"] not in UNDECIDED:
            continue
        old = prior.get(ticker, {})
        queue[ticker] = dict(reason=record["status"], fields=record.get("missing_fields", []),
                             scans=old.get("scans", 0)+1, first_seen=old.get("first_seen", captured),
                             last_chart=captured if record.get("chart_attempted") else old.get("last_chart"),
                             last_attempt=captured if record.get("repair_attempted") else old.get("last_attempt"))
    root.mkdir(parents=True, exist_ok=True)
    (root / "screen-retry.json").write_text(json.dumps(queue, separators=(",", ":")))
    return dict(total=len(records), decided=len(records)-len(queue), queued=len(queue),
                resolved=sum(t in records and t not in queue for t in prior),
                oldest=max((q["scans"] for q in queue.values()), default=0))


def chart_fields(payload, ticker, day, q):
    """Fill missing liquidity/technical inputs only from an aligned US daily chart."""
    import math
    result = payload["chart"]["result"][0]
    meta = result["meta"]
    stamp = meta.get("regularMarketTime")
    if (not stamp or meta.get("symbol") != ticker or meta.get("currency") != "USD"
            or meta.get("exchangeTimezoneName") != "America/New_York"
            or datetime.fromtimestamp(stamp, ET).date().isoformat() != day
            or q.get("regularMarketTime") != stamp or q.get("currency") != "USD"):
        return {}
    dates = [datetime.fromtimestamp(ts, ET).date().isoformat() for ts in result["timestamp"]]
    if not dates or dates[-1] != day or dates != sorted(set(dates)):
        return {}
    bars = result["indicators"]["quote"][0]
    close = bars["close"]
    if (not close or len(close) != len(dates) or not close[-1]
            or abs(close[-1] / q["regularMarketPrice"] - 1) > .0001):
        return {}
    fields = {}
    for dest, key, n, agg in (("averageDailyVolume3Month", "volume", 63, lambda a: sum(a)/63),
                              ("fiftyDayAverage", "close", 50, lambda a: sum(a)/50),
                              ("twoHundredDayAverage", "close", 200, lambda a: sum(a)/200),
                              ("fiftyTwoWeekHigh", "high", 252, max),
                              ("fiftyTwoWeekLow", "low", 252, min)):
        series = bars.get(key, [])
        tail = series[-n:]
        if (q.get(dest) is None and len(series) == len(dates) and len(tail) == n
                and all(isinstance(v, (int, float)) and math.isfinite(v) and
                        (v >= 0 if key == "volume" else v > 0) for v in tail)
                and (datetime.fromisoformat(day)-datetime.fromisoformat(dates[-n])).days <= n*1.6):
            fields[dest] = agg(tail)
    return fields
