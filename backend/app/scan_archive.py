"""Publish auditable observations, keeping every run and a daily forward-replay input."""

import gzip
import json
from collections import Counter
from app.closing_marks import archive_marks, screen_bar
from app.scan_clock import parse
from app.public_sources import exchange_close, saved_source, persist_source
from app.strategy_review import paired_review
from app.benchmarks import compare, market_momentum
from app.market_policy import MIN_COVERAGE, coverage
from app.research_signals import enrich_signals
from app.trader_lab import enrich_lab, EXPERIMENTS
from app.session_quotes import screen_queue
import statistics, math

from app.forward_research import MODES, ranked_candidates, replay


def can_finish_observation(prior, scan, ready):
    """Only replace an incomplete observation before its first possible fill."""
    day = scan["as_of_date"]
    if not ready or prior.get("date") != day or prior.get("ready") is not False:
        return False
    from app.p10_tracking import when

    captured = parse(prior.get("captured_at"))
    start = parse(scan.get("started_at"))
    completed = parse(scan.get("completed_at"))
    if not (captured and start and completed and captured <= start <= completed):
        return False
    try:
        close, _, opening = when(day)
    except (ValueError, TypeError, OverflowError):
        return False
    return close <= start and completed < opening


def strategy_candidates(day, side, targets):
    """Expose the ranked ticker lists for this close without any order parameters."""
    return {
        "day": day,
        "side": side,
        "by_mode": {
            mode: [pick["ticker"] for pick in picks]
            for mode, picks in targets.items()
        },
    }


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
    enrich_lab(stocks, history, bars, day, audit)
    audit["screen_queue"] = screen_queue(records, out / "history", scan["completed_at"])
    prior = next((o for o in reversed(history) if o["date"] < day), {})
    valid_prior = prior.get("date") and prior["date"] == (
        audit.get("spy_total") or {}
    ).get("start")
    for r in rows:
        setup = (
            prior.get("setups", {}).get(r["ticker"])
            if valid_prior and prior.get("ready")
            else None
        )
        if (
            setup
            and not r.get("split_today")
            and r.get("price")
            and r["price"] > setup
            and (r.get("rel_volume") or 0) >= 1.5
        ):
            r.update(confirmed=True, breakout_level=setup)
    audit["lab"]["confirmed"] = sum(bool(r.get("confirmed")) for r in rows)
    retire_path = out / "history" / "retired.json"
    retired = json.loads(retire_path.read_text()) if retire_path.exists() else {}
    audit["daily_observation"] = next(
        (h["captured_at"] for h in history if h["date"] == day), None
    )
    started = scan["started_at"]
    filename = "history/scans/" + started.replace(":", "") + ".json.gz"
    audit["archive_url"] = filename
    regime = scan.get("regime", {})
    if (regime.get("source") == "YAHOO_FINANCE_LIVE" and regime.get("regime_verified")
            and regime.get("macro_day") == day and regime.get("etf_factors")):
        audit["confirmed_etf_factors"] = regime["etf_factors"]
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
    # Keep the exact dated audit available for downloads. A compact grouping
    # in the same snapshot lets the UI find all outcomes without a second
    # unversioned fetch at the boundary between two Pages publications.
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
    grouped = {}
    for ticker, (screen, deep, _, _, wait) in lookup.items():
        grouped.setdefault((screen, deep, wait), []).append(ticker)
    audit["scan_lookup"] = [[*key, tickers] for key, tickers in grouped.items()]
    captured = parse(scan["completed_at"])
    held = set(audit.get("quote_holds", ()))
    for sym, r in records.items():
        if sym not in bars:
            bar = screen_bar(r, day, captured, sym in held)
            if bar:
                bars[sym] = bar
    routed_rows = [
        r for r in rows if not r.get("trade_hold")
        and (regime.get("market_side") != "BEAR" or r.get("defensive_ok"))
    ]
    audit["lab"]["defensive_eligible"] = sum(
        bool(r.get("defensive_ok")) and not r.get("trade_hold")
        and r.get("gate") in {"PASS","SECTOR_ROUTED"}
        and not r.get("financial_hold") and not r.get("supplement") for r in rows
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
                    "cost_spread",
                    "stress_spread",
                    "trade_hold",
                    "defensive_ok",
                    "peer_group",
                    "shock_return",
                    "pivot",
                    "breakout_level",
                    "confirmed",
                    "dollar_volume",
                )
            }
            for r in ranked_candidates(routed_rows, mode)
        ]
        for mode in MODES
    }
    for pick in targets["VCP_STAGED"]:
        pick["pivot"] = pick["breakout_level"]
    audit["lab"]["candidates"] = {
        k: [r["ticker"] for r in targets[k]] for k in EXPERIMENTS
    }
    spy_close = exchange_close("SPY", day)
    if spy_close is None:
        previous = saved_source(out, "SPY", day)
        spy_close = previous.get("nasdaq_close") if previous.get("day") == day else None
    if spy_close is not None:
        persist_source(out, "SPY", day, spy_close, [])
    ready = audit.get("ranking_ready", False)
    audit["candidate_counts"] = {key: len(value) for key, value in targets.items()}
    audit["strategy_candidates"] = strategy_candidates(
        day, regime.get("market_side"), targets
    )
    obs = dict(
        ready=ready,
        universe_momentum=market_momentum(audit.get("discovered_candidates", [])),
        spy_total=audit.get("spy_total"),
        archive=filename,
        version=4,
        market_side=regime.get("market_side"),
        regime_verified=bool(regime.get("regime_verified")),
        market_signal=regime.get("signal"),
        etf_factors=regime.get("etf_factors"),
        etf_discount=regime.get("etf_discount"),
        trend10=audit.get("trend10"),
        bill=audit.get("bill"),
        retired=sorted(retired),
        blend_ready=bool(targets["BLEND_FULL"]),
        execution={
            r["ticker"]: {
                key: r.get(key)
                for key in (
                    "cost_spread",
                    "stress_spread",
                    "volatility",
                    "dollar_volume",
                    "trade_hold",
                    "defensive_ok",
                    "peer_group",
                    "dte",
                    "shock_return",
                    "exit20",
                )
            }
            for r in rows
        },
        events={
            r["ticker"]: r["earnings_event"] for r in rows if r.get("earnings_event")
        },
        setups={
            r["ticker"]: r["pivot"]
            for r in rows
            if r.get("st2")
            and r.get("vcp_p")
            and r["gate"] in {"PASS", "SECTOR_ROUTED"}
            and not r.get("financial_hold")
            and not r.get("trade_hold")
            and not r.get("supplement")
            and (r.get("pivot") or 0) >= r["price"]
        },
        gross_limit=regime.get("max_gross_exposure_pct", 0) / 100,
        risk_multiplier=regime.get("risk_multiplier", 0),
        consensus={
            r["ticker"]: r["next_consensus"]
            for r in rows
            if r.get("next_consensus") and r["next_consensus"]["date"] > day
        },
        estimates={
            r["ticker"]: [
                r.get("eps_forward"),
                r.get("eps_period"),
                r.get("eps_source"),
            ]
            for r in rows
            if r.get("eps_forward") and r.get("eps_period") and not r.get("quote_hold")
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
    upgrade = bool(history) and can_finish_observation(history[-1], scan, ready)
    if audit.get("session_confirmed") and not audit.get("intraday") and (not audit["daily_observation"] or upgrade):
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
    from app.regime_model import etf_forward
    from app.etf_receipts import aligned_history
    valuation = aligned_history(out, history, scan)
    audit["etf_forward"] = etf_forward(valuation)
    audit["benchmarks"] = compare(valuation)
    audit["observation_archive"] = history[-1].get("archive")
    audit["observation_day"] = (
        history[-1]["date"] if audit["observation_archive"] else None
    )
    (out / "history" / "benchmarks.json").write_text(
        json.dumps(audit["benchmarks"], allow_nan=False)
    )
    # Start new sleeves only when their first contemporaneous targets have been frozen.
    trial = [h for h in history if h.get("version", 2) >= 3] or [
        dict(history[-1], targets={}, ready=False, allow_entries=False)
    ]
    audit["valuation_repairs"] = {}
    marks = archive_marks(out, audit["valuation_repairs"])
    ports = {
        mode: replay(trial if mode in EXPERIMENTS else history, mode, marks=marks)
        for mode in MODES
    }
    stressed = {
        mode: replay(trial if mode in EXPERIMENTS else history, mode, cost_bps=20, marks=marks)
        for mode in MODES
    }
    controls = [replay(trial, "MOM_12_2", cost_bps=k, marks=marks) for k in (10, 20)]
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
            round(
                100
                * (
                    history[-1]["spy_close"]
                    / (trial if mode in EXPERIMENTS else history)[0]["spy_close"]
                    - 1
                ),
                3,
            )
            if (trial if mode in EXPERIMENTS else history)[0].get("spy_close")
            and history[-1].get("spy_close")
            else None
        )
        port["stale_marks"] = [
            p["ticker"]
            for p in port["open_positions"]
            if p["mark_date"] != port["as_of_date"]
        ]
    review = {
        mode: paired_review(
            port,
            controls[0] if mode in EXPERIMENTS else ports["MOM_12_2"],
            stressed[mode],
            controls[1] if mode in EXPERIMENTS else stressed["MOM_12_2"],
        )
        for mode, port in ports.items()
        if mode != "MOM_12_2"
    }
    for mode in EXPERIMENTS:
        status = review[mode]
        if ports[mode]["sample_pending"]:
            status.update(status="COLLECTING", reasons=["PENDING_FIRST_SIGNAL"])
        if ports[mode]["unavailable_sessions"]:
            status.update(
                status="DATA_HOLD",
                reasons=["MISSING_INPUT"],
                meets_research_thresholds=False,
            )
        # Do not retire a control arm or promote anything to live trading.
        if (
            status["status"] == "REVIEW"
            and not status["meets_research_thresholds"]
            and status.get("holdout_gain_pp", 0) < 0
            and status.get("holdout_stress_pp", 0) < 0
            and mode not in {"BLEND_FIXED", "BLEND_FULL"}
        ):
            retired.setdefault(
                mode, dict(date=history[-1]["date"], reason="FAILED_BOTH_HOLDOUTS")
            )
        if mode in retired:
            status.update(
                status="RETIRED", retired=retired[mode], meets_research_thresholds=False
            )
    if audit.get("session_confirmed"):
        retire_path.write_text(json.dumps(retired))
    audit["allocation_review"] = paired_review(
        ports["BLEND_HALF"],
        ports["BLEND_FIXED"],
        stressed["BLEND_HALF"],
        stressed["BLEND_FIXED"],
    )
    if any(ports[k]["unavailable_sessions"] for k in ("BLEND_HALF", "BLEND_FIXED")):
        audit["allocation_review"].update(
            status="DATA_HOLD", meets_research_thresholds=False
        )
    audit["strategy_review"] = review
    for mode, port in ports.items():
        port["research_status"] = review.get(mode, {}).get("status", "BENCHMARK")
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
