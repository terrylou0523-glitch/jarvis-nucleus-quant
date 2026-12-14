"""Publish auditable observations, keeping every run and a daily forward-replay input."""

import gzip
import json
from collections import Counter
from datetime import datetime
from app.public_sources import exchange_close, saved_source, persist_source
from app.strategy_review import paired_review
from app.benchmarks import compare, market_momentum
from app.market_policy import MIN_COVERAGE, coverage
from app.research_signals import enrich_signals
import statistics, math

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
        fund = audit.get("fund_scores", {}).get(symbol)
        if (
            record.get("model") == "NPORT"
            and fund
            and fund["session"] == scan["as_of_date"]
            and math.isfinite(fund["score"])
            and fund["score"] == record.get("risk_score")
        ):
            record.update(deep_status="SCORED", action="HOLD_MONITOR")
        elif symbol in stocks:
            record["deep_status"] = (
                "DATA_PENDING"
                if stocks[symbol]["row"].get("financial_hold")
                else "SCORED"
            )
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

    if audit.get("groups"):
        audit["groups"] = coverage(audit)
        audit["deep_failed"] = audit["deep_attempted"] - audit["deep_scored"]
        qualified = [r for r in records.values() if r["status"] == "QUALIFIED"]
        audit["qualified_outcomes"] = dict(
            Counter(r.get("deep_status") or "MISSING" for r in qualified)
        )
        audit["coverage_target"] = MIN_COVERAGE
        for tag, stats in audit["groups"].items():
            cohort = [
                records[r["ticker"]]
                for r in audit["discovered_candidates"]
                if r["tag"] == tag
            ]
            stats["remaining"] = max(
                0,
                math.ceil(stats["count"] * MIN_COVERAGE) - stats["scored"],
                math.ceil(stats["companies"] * MIN_COVERAGE) - stats["company_scored"],
            )
            stats["limited"] = sum(
                r.get("deep_status") == "RATE_LIMITED_RETRY" for r in cohort
            )
            stats["pending"] = sum(
                r.get("deep_status") == "DATA_PENDING" for r in cohort
            )
        if any(
            (g["fraction"] or 0) < MIN_COVERAGE
            or (g["company_fraction"] or 0) < MIN_COVERAGE
            for g in audit["groups"].values()
        ):
            audit.update(ranking_ready=False, entry_ready=False)
    day = scan["as_of_date"]
    daily = out / "history" / "observations"
    history = []
    for path in sorted(daily.glob("*.json.gz")):
        with gzip.open(path, "rt") as stream:
            observed = json.load(stream)
            if observed["date"] > day:
                continue
            if not observed.get("spy_close"):
                reference = saved_source(out, "SPY", observed["date"])
                if reference.get("day") == observed["date"]:
                    observed["spy_close"] = reference.get("nasdaq_close")
            history.append(observed)
    rows = [v["row"] for v in stocks.values()]
    enrich_signals(rows, history, day)
    audit["daily_observation"] = next(
        (h["captured_at"] for h in history if h["date"] == day), None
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
            fund_scores=audit.get("fund_scores", {}),
        ),
    )
    pending = sorted(
        t
        for t, r in records.items()
        if r["status"] == "QUALIFIED" and r.get("deep_status") != "SCORED"
    )
    (out / "history" / "pending.json").write_text(json.dumps(pending))
    (out / "history" / "wait-runs.json").write_text(
        json.dumps({t: records[t].get("wait_runs", 1) for t in pending})
    )
    # Small per-ticker index is loaded only when someone searches outside the deep pool.
    lookup = {
        t: [
            r["status"],
            r.get("deep_status"),
            r.get("close_date"),
            r.get("quote_time"),
            r.get("wait_runs"),
        ]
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
    targets = {
        mode: [
            {
                k: r.get(k)
                for k in (
                    "ticker",
                    "sector",
                    "stop",
                    "volatility",
                    "dte",
                    "spread_bps",
                    "dollar_volume",
                )
            }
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
    ready = audit.get("ranking_ready", False)
    audit["candidate_counts"] = {key: len(value) for key, value in targets.items()}
    regime = scan.get("regime", {})
    obs = dict(
        ready=ready,
        universe_momentum=market_momentum(audit.get("discovered_candidates", [])),
        spy_total=audit.get("spy_total"),
        archive=filename,
        version=2,
        gross_limit=regime.get("max_gross_exposure_pct", 0) / 100,
        risk_multiplier=regime.get("risk_multiplier", 0),
        estimates={
            r["ticker"]: [r.get("eps_forward"), r.get("eps_period")]
            for r in rows
            if r.get("eps_forward")
        },
        returns={s: item["returns"] for s, item in stocks.items()},
        date=day,
        captured_at=scan["completed_at"],
        bars=bars,
        targets=targets,
        scored=sorted(
            r["ticker"]
            for r in rows
            if not r.get("financial_hold")
            and not r.get("quote_hold")
            and not r.get("supplement")
        ),
        spy_close=spy_close,
        deep_scored=audit["deep_scored"],
        deep_attempted=audit["deep_attempted"],
        allow_entries=ready
        and audit.get("entry_ready", False)
        and bool(scan.get("regime", {}).get("new_entries_allowed", False))
        and scan.get("regime", {}).get("source") == "YAHOO_FINANCE_LIVE",
    )
    same_day = history and history[-1]["date"] == day
    upgrade = (
        same_day and history[-1].get("ready") is False and ready and started[:10] == day
    )
    if audit.get("session_confirmed") and (not audit["daily_observation"] or upgrade):
        if upgrade:
            history.pop()
        write_gzip(daily / (day + ".json.gz"), obs)
        history.append(obs)
        audit["daily_observation"] = obs["captured_at"]
    if not history:
        # Render a provisional cash balance without adding an intraday observation to history.
        history = [dict(obs, targets={}, allow_entries=False, ready=False)]
    # Add benchmark metadata to an earlier same-day observation from its own published input only.
    supplements = out / "history" / "benchmarks"
    for h in history:
        sidecar = supplements / (h["date"] + ".json")
        if sidecar.exists():
            meta = json.loads(sidecar.read_text())
            if meta["archive"] == h.get("archive"):
                h.update(meta)
        elif (
            h["date"] == day
            and h.get("archive")
            and not h.get("universe_momentum")
            and audit.get("session_confirmed")
        ):
            with gzip.open(out / h["archive"], "rt") as f:
                original = json.load(f)["audit"]
            if original.get("session_confirmed"):
                info = dict(
                    archive=h["archive"],
                    universe_momentum=market_momentum(
                        original["discovered_candidates"]
                    ),
                    spy_total=audit.get("spy_total"),
                )
                supplements.mkdir(exist_ok=True, parents=True)
                sidecar.write_text(json.dumps(info))
                h.update(info)
    audit["benchmarks"] = compare(history)
    audit["observation_archive"] = history[-1].get("archive")
    audit["observation_day"] = (
        history[-1]["date"] if audit["observation_archive"] else None
    )
    (out / "history" / "benchmarks.json").write_text(
        json.dumps(audit["benchmarks"], allow_nan=False)
    )
    ports = {mode: replay(history, mode) for mode in MODES}
    stressed = {mode: replay(history,mode,cost_bps=20) for mode in MODES}
    for mode, port in ports.items():
        cost_test = stressed[mode]
        port["double_cost_return_pct"] = cost_test["total_return_pct"]
        levels = [pt[1] for pt in port["curve_pts"]]
        returns = sorted(b / a - 1 for a, b in zip(levels, levels[1:]) if a)
        downside = (
            math.sqrt(sum(min(r, 0) ** 2 for r in returns) / len(returns))
            if returns
            else 0
        )
        vol = statistics.stdev(returns) if len(returns) > 1 else 0
        port["sharpe"] = (
            round(statistics.mean(returns) * math.sqrt(252) / vol, 2)
            if vol and len(returns) >= 20
            else None
        )
        port["sortino"] = (
            round(statistics.mean(returns) * math.sqrt(252) / downside, 2)
            if downside and len(returns) >= 20
            else None
        )
        port["turnover_pct"] = round(
            100
            * sum(r["notional_usd"] for r in port["trade_ledger"])
            / statistics.mean(levels),
            2,
        )
        port["annualized_pct"] = (
            round(100 * ((levels[-1] / levels[0]) ** (252 / len(returns)) - 1), 2)
            if len(returns) >= 252
            else None
        )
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
        port["stale_marks"] = [
            p["ticker"]
            for p in port["open_positions"]
            if p["mark_date"] != port["as_of_date"]
        ]
    review = {
        mode: paired_review(port, ports["MOM_12_2"], stressed[mode], stressed["MOM_12_2"])
        for mode, port in ports.items()
        if mode != "MOM_12_2"
    }
    audit["strategy_review"]=review
    for mode, port in ports.items():
        port["research_status"]=review.get(mode,{}).get("status","BENCHMARK")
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
                "sharpe",
                "sortino",
                "annualized_pct",
                "turnover_pct",
            )
        }
        bt[aliases.get(mode, mode)].update(curve=port["curve_pts"], delisted=[])
    return ports, bt
