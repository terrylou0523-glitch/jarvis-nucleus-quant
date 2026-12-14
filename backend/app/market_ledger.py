"""One compressed, indexed SQLite partition per completed trading day in Pages history."""

import gzip
import json
import sqlite3
from datetime import datetime
from zoneinfo import ZoneInfo


def publish_health(out, scan, stocks):
    audit = scan["full_market_audit"]
    report = audit.get("service_report")
    if not report:
        return
    root = out / "history"
    root.mkdir(exist_ok=True, parents=True)
    day = scan["as_of_date"]
    records = audit["decisions"]
    partition = None
    if audit["session_confirmed"]:
        path = root / "market" / (day + ".sqlite.gz")
        path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(":memory:")
        try:
            db.execute("""CREATE TABLE market(ticker TEXT PRIMARY KEY,session TEXT,quote_time INTEGER,
             price REAL,source TEXT,screen TEXT,deep_status TEXT,filing_period TEXT,sec_fields TEXT,
             captured_at TEXT,model TEXT, fund_risk REAL) WITHOUT ROWID""")

            def rows():
                for t, record in sorted(records.items()):
                    row = stocks.get(t, {}).get("row", {})
                    stamp = record.get("quote_time")
                    price = (
                        record.get("price")
                        if stamp
                        and datetime.fromtimestamp(stamp, ZoneInfo("America/New_York"))
                        .date()
                        .isoformat()
                        == day
                        else None
                    )
                    source = "Yahoo" if price else None
                    if row.get("quote_date") == day:
                        price = row["price"]
                        source = row.get("quote_source")
                    yield (
                        t,
                        day,
                        stamp,
                        price,
                        source,
                        record["status"],
                        record.get("deep_status"),
                        audit.get("latest_periods", {}).get(t),
                        json.dumps(audit.get("sec_fields", {}).get(t)),
                        scan["completed_at"],
                        record.get("model"),
                        record.get("risk_score"),
                    )

            db.executemany(
                "INSERT INTO market VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", rows()
            )
            db.commit()
            path.write_bytes(gzip.compress(db.serialize(), compresslevel=6, mtime=0))
            partition = path.relative_to(out).as_posix()
        finally:
            db.close()
    (out / "funds.json").write_text(
        json.dumps(
            dict(session=day, funds=audit.get("fund_scores", {})), allow_nan=False
        )
    )
    report = dict(
        report,
        groups=audit.get("groups", {}),
        session=day,
        updated=scan["completed_at"],
        total=len(records),
        screening=audit.get("status_counts",{}),
        quote_repair=audit.get("quote_repair",{}),
        valid=audit["full_market_funnel"]["total_evaluated"],
        qualified=audit["status_counts"].get("QUALIFIED", 0),
        outcomes=audit["qualified_outcomes"],
        cache=audit.get("cache_hits", 0),
        ready=audit["entry_ready"],
        recovery=bool(audit.get("quote_recovery")),
        confirmed=audit["session_confirmed"],
        partition=partition,
    )
    (root / "providers.json").write_text(json.dumps(report, allow_nan=False))

    # Fixed public export. The private dashboard fetches the same URL for every
    # portfolio, so no account IDs, quantities or symbols are sent to Pages.
    research = {}
    if report["confirmed"]:
        for symbol, stock in stocks.items():
            row = stock.get("row", {})
            if (row.get("quote_date") != day or row.get("quote_hold", True)
                    or not (row.get("price") or 0) > 0):
                continue
            iv = row.get("iv_base")
            if row.get("financial_hold", True) or row.get("supplement") or not (iv or 0) > 0:
                iv = None
            research[symbol] = dict(close=row["price"], iv=iv)
    (root / "research-index.json").write_text(
        json.dumps(dict(session=day, updated=report["updated"], confirmed=report["confirmed"],
                        total=report["total"], valid=report["valid"], stocks=research),
                   allow_nan=False, separators=(",", ":"))
    )
