"""Clock and publication receipts for the existing Pages market scanner.

Use an actual attempt's start time to assign a slot. A long-running scan
started before the next deadline cannot satisfy that next deadline.
"""

from datetime import UTC, datetime, timedelta, timezone

HKT = timezone(timedelta(hours=8))
# ISO weekdays in Hong Kong. These are coverage targets, independent of
# when GitHub gets around to starting a scheduled job.
TARGETS = (
    (range(2, 7), 6, 30),
    (range(2, 7), 8, 0),
    (range(2, 7), 12, 0),
    (range(2, 7), 17, 0),
    (range(1, 6), 21, 0),
)
TRIGGERS = ("schedule", "push", "workflow_dispatch")
GRACE_MINUTES = 45


def iso(dt):
    return dt.astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def parse(value):
    if not isinstance(value, str):
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return dt.astimezone(UTC) if dt.tzinfo else None
    except (ValueError, OverflowError):
        return None


def slots(now):
    local = now.astimezone(HKT)
    for offset in range(-7, 8):
        day = local + timedelta(days=offset)
        for weekdays, hour, minute in TARGETS:
            if day.isoweekday() in weekdays:
                yield day.replace(hour=hour, minute=minute, second=0, microsecond=0)


def plan(now, trigger, prior):
    """Coalesce missed deadlines. Never simulate a historical fill or close."""
    if trigger not in TRIGGERS:
        raise ValueError("Unknown market scan trigger")
    targets = list(slots(now))
    due = max(t for t in targets if t <= now)
    following = min(t for t in targets if t > now)
    clock = prior.get("scan", {})
    started = parse(clock.get("started_at"))
    completed = parse(clock.get("completed_at"))
    valid = bool(started and completed and started <= completed <= now)
    covered = valid and started >= due and clock.get("ready") is True
    # Avoid sending another full request to a throttled upstream every hour.
    # A partial report gets one follow-up in this window; failed jobs publish
    # nothing, so they remain eligible on the next independent wake-up.
    repeated = valid and started >= due and clock.get("slot_attempt", 0) >= 2
    # Neither Sunday nor Monday morning is a catch-up for Friday's US close.
    outside = now.astimezone(HKT).isoweekday() == 7 or now - due >= timedelta(hours=12)
    reason = "due"
    if trigger == "schedule":
        if outside:
            reason = "outside"
        elif covered:
            reason = "covered"
        elif repeated:
            reason = "partial_limit"
    last_ok = parse(clock.get("last_ready_start")) if valid else None
    if last_ok and last_ok > started:
        last_ok = None
    missed = sum(last_ok < t < due for t in targets) if last_ok else 0
    late = now - due >= timedelta(minutes=30)
    retry = bool(valid and started >= due and not covered)
    current = bool(valid and started >= due)
    return {
        "run": reason == "due",
        "reason": reason,
        "trigger": trigger,
        "target_at": None if outside else iso(due),
        "next_at": iso(following),
        "catch_up": not outside and not covered and (missed > 0 or late or retry),
        "slot_attempt": clock.get("slot_attempt", 1) + 1 if current else 1,
        "ai": trigger != "schedule"
        or (not outside and (due.hour, due.minute) == (6, 30) and not current),
    }


def receipt(meta, trigger, prior, attempt, expected_close):
    """Describe only the market batch whose bytes will be published."""
    latest = meta["scanner_status"]["latest_run"]
    start, end = parse(latest["started_at"]), parse(latest["completed_at"])
    if (
        not start
        or not end
        or end < start
        or latest["universe_scope"] != "US_FULL_MARKET"
    ):
        raise ValueError("Missing or inconsistent full-market run times")
    p = plan(start, trigger, prior)
    a = meta["full_market_audit"]
    old = prior.get("scan", {})
    if (parse(old.get("started_at")) or start) > start:
        raise ValueError("Refusing to roll back the published scan")
    if meta["as_of_date"] < old.get("session", ""):
        raise ValueError("Refusing to publish an older market close")
    current = (
        meta["as_of_date"] == a.get("quote_reference_session") == expected_close
        and a.get("session_confirmed") is True
    )
    ready = current and a.get("ranking_ready") is True and not a.get("quote_recovery")
    scheduled = trigger == "schedule" and ready
    return {
        "started_at": iso(start),
        "completed_at": iso(end),
        "session": meta["as_of_date"],
        "expected_session": expected_close,
        "ready": bool(ready),
        "coverage": {name:{k: g[k] for k in ("companies", "company_scored", "count", "scored", "remaining") if k in g}
                     for name, g in a.get("groups", {}).items()},
        "unscored": {k:v for k,v in a.get("qualified_outcomes", {}).items() if k != "SCORED"},
        "filing_checks": a.get("service_report", {}).get("stats", {}).get("filing_checks"),
        "trigger": trigger,
        "last_ready_start": iso(start) if ready else old.get("last_ready_start"),
        "last_ready_at": iso(end) if ready else old.get("last_ready_at"),
        "last_scheduled_at": iso(end) if scheduled else old.get("last_scheduled_at"),
        "attempt": attempt,
        "grace_minutes": GRACE_MINUTES,
        **{k: p[k] for k in ("target_at", "next_at", "catch_up", "slot_attempt")},
    }


def last_close(instant):
    """Newest NYSE close available at the *start* of an attempt, including half days."""
    import exchange_calendars

    nyse = exchange_calendars.get_calendar("XNYS")
    day = nyse.date_to_session(
        instant.astimezone(UTC).date().isoformat(), direction="previous"
    )
    if nyse.session_close(day).to_pydatetime() > instant:
        day = nyse.previous_session(day)
    return day.date().isoformat()
