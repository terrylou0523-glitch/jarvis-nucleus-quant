"""Publish auditable observations, keeping every run and a daily forward-replay input."""

import gzip
import json
from collections import Counter
from datetime import datetime
from app.public_sources import exchange_close, saved_source, persist_source
from app.strategy_review import paired_review

from app.forward_research import ET, MODES, ranked_candidates, replay


def write_gzip(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(path, "wt", encoding="utf-8") as stream:
        json.dump(
            value, stream, ensure_ascii=False, separators=(",", ":"), allow_nan=False
        )


def publish_observations(out, scan, stocks, statements, bars, macro):
    audit = scan["full_market_audit"]
    records = audit["decisions"]
    for symbol, record in records.items():
        if symbol in stocks:
            record["deep_status"] = "SCORED"
            record["action"] = stocks[symbol]["row"]["action"]
        elif record.get("deep_status") in {"INGESTED", "SCORED"}:
            record["deep_status"] = "NO_CURRENT_SCORE"
    audit["deep_scored"] = sum(
        r.get("deep_status") == "SCORED" for r in records.values()
    )
    audit["status_counts"] = dict(Counter(r["status"] for r in records.values()))
    audit["deep_counts"] = dict(
        Counter(r["deep_status"] for r in records.values() if r.get("deep_status"))
    )
    started = scan["started_at"]
    filename = "history/scans/" + started.replace(":", "") + ".json.gz"
    audit["archive_url"] = filename
    write_gzip(
        out / filename,
        dict(
            date=scan["as_of_date"],
            captured_at=scan["completed_at"],
            audit=audit,
            scores={s: v["row"] for s, v in stocks.items()},
            financials=statements,
        ),
    )
    pending = sorted(
        t
        for t, r in records.items()
        if r["status"] == "QUALIFIED" and r.get("deep_status") != "SCORED"
    )
    (out / "history" / "pending.json").write_text(json.dumps(pending))
    # Small per-ticker index is loaded only when someone searches outside the deep pool.
    lookup = {
        t: [r["status"], r.get("deep_status"), r.get("close_date"), r.get("quote_time")]
        for t, r in records.items()
    }
    (out / "scan-index.json").write_text(json.dumps(lookup, separators=(",", ":")))
    day = scan["as_of_date"]
    for sym, r in records.items():
        if sym in bars or not r.get("quote_time") or not r.get("price"):
            continue
        stamp = datetime.fromtimestamp(r["quote_time"], ET)
        if (
            stamp.date().isoformat() == day
            and stamp.hour >= 16
            and r.get("currency") in (None, "USD")
        ):
            bars[sym] = dict(
                close=r["price"],
                open=r.get("open"),
                low=r.get("low"),
                hold=not r.get("prev_close")
                or abs(r["price"] / r["prev_close"] - 1) > 0.25,
            )
    rows = [v["row"] for v in stocks.values()]
    targets = {
        mode: [
            {k: r.get(k) for k in ("ticker", "sector", "stop")}
            for r in ranked_candidates(rows, mode)
        ]
        for mode in MODES
    }
    spy_close = exchange_close("SPY", day)
    if spy_close is None:
        previous = saved_source(out, "SPY", day)
        spy_close = previous.get("nasdaq_close") if previous.get("day") == day else None
    if spy_close is not None:
        persist_source(out, "SPY", day, spy_close, [])
    obs = dict(
        date=day,
        captured_at=scan["completed_at"],
        bars=bars,
        targets=targets,
        scored=sorted(stocks),
        spy_close=spy_close,
        deep_scored=audit["deep_scored"],
        deep_attempted=audit["deep_attempted"],
        allow_entries=bool(scan.get("regime", {}).get("new_entries_allowed", False))
        and scan.get("regime", {}).get("source") == "YAHOO_FINANCE_LIVE",
    )
    daily = out / "history" / "observations"
    if not (daily / (day + ".json.gz")).exists():
        write_gzip(daily / (day + ".json.gz"), obs)
    history = []
    for path in sorted(daily.glob("*.json.gz")):
        with gzip.open(path, "rt") as stream:
            observed = json.load(stream)
            if not observed.get("spy_close"):
                reference = saved_source(out, "SPY", observed["date"])
                if reference.get("day") == observed["date"]:
                    observed["spy_close"] = reference.get("nasdaq_close")
            history.append(observed)
    ports = {mode: replay(history, mode) for mode in MODES}
    for mode, port in ports.items():
        cost_test = replay(history, mode, cost_bps=20)
        port["double_cost_return_pct"] = cost_test["total_return_pct"]
        levels = [pt[1] for pt in port["curve_pts"]]
        returns = sorted(b / a - 1 for a, b in zip(levels, levels[1:]) if a)
        port["worst_5pct_mean_pct"] = (
            round(
                100
                * sum(returns[: max(1, len(returns) // 20)])
                / max(1, len(returns) // 20),
                3,
            )
            if len(returns) >= 20
            else None
        )
        port["spy_price_return_pct"] = (
            round(100 * (history[-1]["spy_close"] / history[0]["spy_close"] - 1), 3)
            if history[0].get("spy_close") and history[-1].get("spy_close")
            else None
        )
        port["research_status"] = (
            "COLLECTING"
            if len(history) < 252 or port["closed_count"] < 30
            else "READY_FOR_REVIEW"
        )
        port["stale_marks"] = [
            p["ticker"]
            for p in port["open_positions"]
            if p["mark_date"] != port["as_of_date"]
        ]
    review = {
        mode: paired_review(port, ports["MOM_12_2"])
        for mode, port in ports.items()
        if mode != "MOM_12_2"
    }
    (out / "history" / "strategy-review.json").write_text(
        json.dumps(review, allow_nan=False)
    )
    bt = {}
    aliases = {"MM_VCP": "MM_PROGRESSIVE", "VALUE": "VALUE_COMPOSITE"}
    for mode, port in ports.items():
        bt[aliases.get(mode, mode)] = {
            k: port[k]
            for k in (
                "total_return_pct",
                "max_drawdown_pct",
                "win_rate_pct",
                "double_cost_return_pct",
                "closed_count",
            )
        }
        bt[aliases.get(mode, mode)].update(curve=port["curve_pts"], delisted=[])
    return ports, bt
