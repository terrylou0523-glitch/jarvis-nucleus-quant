"""Point-in-time features for the public paper portfolios. No broker access."""

from collections import defaultdict
from datetime import date, datetime, timezone
import math
from statistics import median, mean, quantiles
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")
BLENDS = ("BLEND_FULL", "BLEND_HALF", "BLEND_CASH", "BLEND_FIXED")
EXPERIMENTS = (*BLENDS, "VCP_STAGED", "BREAKOUT_55")


def number(x):
    return isinstance(x, (int, float)) and math.isfinite(x)


def fiscal_date(value):
    try:
        if number(value) or str(value).isdigit():
            return datetime.fromtimestamp(int(value), timezone.utc).date().isoformat()
        return date.fromisoformat(str(value)).isoformat()
    except (OSError, TypeError, ValueError, OverflowError):
        return None


def revision(r, history, day):
    """Compare the same forward series. A split with uncertain adjustment starts a new baseline."""
    value = r.get("eps_forward")
    end = r["eps_period"] = fiscal_date(r.get("eps_period"))
    r.pop("revision", None)
    if not number(value) or not end or end <= day:
        return "NO_PERIOD_OR_EPS"
    if r.get("split_today"):
        return "SPLIT"
    for h in reversed(history):
        age = (date.fromisoformat(day) - date.fromisoformat(h["date"])).days
        if not 0 < age <= 45:
            continue
        if h.get("bars", {}).get(r["ticker"], {}).get("split"):
            return "SPLIT"
        old = h.get("estimates", {}).get(r["ticker"])
        if not old or age < 20 or len(old) < 2 or fiscal_date(old[1]) != end:
            continue
        if not number(old[0]) or not abs(old[0]) > 0.001:
            continue
        if len(old) > 2 and old[2] != r.get("eps_source"):
            continue
        r.update(
            revision=(value - old[0]) / abs(old[0]),
            revision_base=h["date"],
            prior_eps=old[0],
        )
        return "MATCHED"
    return "COLLECTING"


def price_map(frame, key):
    if key not in frame:
        return {}
    return {
        t.date().isoformat(): float(v)
        for t, v in frame[key].items()
        if number(v) and v > 0
    }


def trend_signal(prices, day):
    # Only months strictly before the session month can be complete.
    closes = {}
    for d in sorted(prices):
        if d[:7] < day[:7] and prices[d] > 0:
            closes[d[:7]] = (d, prices[d])
    months = list(closes.values())[-10:]
    ids = [int(d[:4]) * 12 + int(d[5:7]) for d, _ in months]
    now = int(day[:4]) * 12 + int(day[5:7])
    if ids != list(range(now - 10, now)) or any(int(d[-2:]) < 24 for d, _ in months):
        return None
    avg = mean(x for _, x in months)
    return dict(
        end=months[-1][0],
        above=months[-1][1] > avg,
        sma=round(avg, 3),
        close=round(months[-1][1], 3),
        source="SPY_ADJ",
    )


def daily_changes(prices, day):
    dates = sorted(d for d in prices if d <= day)
    return {
        b: prices[b] / prices[a] - 1 for a, b in zip(dates, dates[1:]) if prices[a] > 0
    }


def event_windows(row, changes, benchmark):
    # Dates are matched to an external session calendar, never count over a missing bar.
    event = row.get("earnings_event") or {}
    phase = event.get("phase")
    when = event.get("date")
    if (
        not when
        or phase not in ("PRE", "POST")
        or not benchmark
        or when not in benchmark
    ):
        return {}
    days = sorted(d for d in benchmark if d > when or (d == when and phase == "PRE"))
    result = {}
    for n in (1, 5, 20):
        window = days[:n]
        if len(window) < n or any(d not in changes for d in window):
            break
        gross = math.prod(1 + changes[d] for d in window) - 1
        result[str(n)] = dict(
            end=window[-1],
            total=gross,
            vs_spy=gross - (math.prod(1 + benchmark[d] for d in window) - 1),
            drift=None,
        )
        # A five-session drift after the first close needs six sessions.
        after = days[1 : n + 1]
        if n > 1 and len(after) == n and all(d in changes for d in after):
            drift = math.prod(1 + changes[d] for d in after) - 1
            result[str(n)].update(
                drift=drift,
                drift_end=after[-1],
                drift_vs_spy=drift - (math.prod(1 + benchmark[d] for d in after) - 1),
            )
    return result


def sector_window(sym, stocks, dates, semi):
    r = stocks[sym]["row"]
    if r.get("peer_group") == "Semiconductors" and all(d in semi for d in dates):
        return math.prod(1 + semi[d] for d in dates) - 1, "SOX", 0
    if r.get("sector") in (None, "Unknown", ""):
        return None
    peers = [
        s["returns"]
        for t, s in stocks.items()
        if t != sym
        and s["row"]["sector"] == r["sector"]
        and not s["row"].get("quote_hold")
        and all(d in s["returns"] for d in dates)
    ]
    if len(peers) >= 5:
        return (
            median(math.prod(1 + p[d] for d in dates) - 1 for p in peers),
            "SECTOR_MEDIAN",
            len(peers),
        )


def stock_inputs(history, annual, fields):
    end = history[-1]["trade_date"]
    known = [a for a in annual if a.get("filing_date") and a["filing_date"] <= end]
    # EBIT less interest / book equity is a proxy, not the French portfolio.
    op = None
    if known:
        last = known[0]
        eq = last.get("shareholders_equity")
        if (eq or 0) > 0 and all(
            number(last.get(k)) for k in ("ebit", "interest_expense")
        ):
            op = (last["ebit"] - abs(last["interest_expense"])) / eq
    result = dict(
        op_proxy=op,
        split_today=fields.get("split_ratio"),
        eps_source="YAHOO_FORWARD",
        next_consensus=fields.get("next_consensus"),
        earnings_event=fields.get("event_info"),
        spread_verified=False,
    )
    from app.screen_metadata import regular_session
    bid, ask = fields.get("bid_time"), fields.get("ask_time")
    if number(bid) and number(ask) and abs(bid - ask) <= 30:
        try:
            stamps = [datetime.fromtimestamp(t, ET) for t in (bid, ask)]
            result["spread_verified"] = all(
                t.date().isoformat() == end and regular_session(t)
                for t in stamps
            )
        except (ValueError, OverflowError, OSError):
            pass
    if len(history) > 55:
        prior = history[-56:-1]
        if all((v.get("high_price") or 0) > 0 for v in prior):
            result["channel55"] = max(v["high_price"] for v in prior)
        if all((v.get("low_price") or 0) > 0 for v in prior[-20:]):
            result["exit20"] = history[-1]["close_price"] < min(
                v["low_price"] for v in prior[-20:]
            )
        volumes = [v.get("volume") for v in prior[-50:]]
        if (
            all(number(v) for v in volumes)
            and sum(volumes) > 0
            and number(history[-1].get("volume"))
        ):
            result["rel_volume"] = history[-1]["volume"] / mean(volumes)
    return result


def observed_spread(row):
    return (
        bool(row.get("spread_verified"))
        and number(row.get("spread_bps"))
        and 0 < row["spread_bps"] <= 100
        and not row.get("quote_hold")
    )


def estimate_costs(rows):
    groups = defaultdict(list)
    for r in rows:
        if observed_spread(r):
            groups[r["sector"]].append(r["spread_bps"])
    pool = [x for v in groups.values() for x in v]
    for r in rows:
        peers = groups[r["sector"]]
        if observed_spread(r):
            source = "TIMED"
            normal = stress = r["spread_bps"]
        elif len(peers) >= 5 or len(pool) >= 10:
            sample = peers if len(peers) >= 5 else pool
            source = "SECTOR" if len(peers) >= 5 else "MARKET"
            normal = median(sample)
            stress = quantiles(sample, n=4, method="inclusive")[2]
        else:
            source = "ASSUMPTION"
            normal, stress = 35, 130
        raw = r.get("spread_bps")
        if number(raw) and not observed_spread(r):
            normal = max(normal, min(1000, raw))
        anomalous = number(raw) and (raw > 100 or raw <= 0)
        r.update(
            cost_source=source,
            cost_spread=normal,
            stress_spread=max(stress, normal),
            trade_hold=bool(
                anomalous or (r.get("dollar_volume") or 0) <= 0 or r.get("quote_hold")
            ),
        )


def enrich_lab(stocks, history, bars, day, audit):
    benchmark = daily_changes(audit.pop("spy_prices", {}), day)
    semi = daily_changes(audit.pop("sox_prices", {}), day)
    rows = [s["row"] for s in stocks.values()]
    estimate_costs(rows)
    consensus = {}
    for h in history:
        if h["date"] >= day:
            continue
        for t, forecast in h.get("consensus", {}).items():
            if (
                h["date"] < forecast["date"]
                and datetime.fromisoformat(h["captured_at"])
                .astimezone(ET)
                .date()
                .isoformat()
                < forecast["date"]
            ):
                consensus[t, forecast["date"]] = dict(forecast, observed=h["date"])
    for sym, item in stocks.items():
        r = item["row"]
        changes = item["returns"]
        event = r.get("earnings_event")
        if not event:
            # Retain a previously observed release if the calendar rolls to next quarter.
            for old in reversed(history):
                if old["date"] >= day:
                    continue
                if (
                    date.fromisoformat(day) - date.fromisoformat(old["date"])
                ).days > 40:
                    break
                seen = old.get("events", {}).get(sym)
                if (
                    seen
                    and 0
                    <= (date.fromisoformat(day) - date.fromisoformat(seen["date"])).days
                    <= 40
                ):
                    event = r["earnings_event"] = seen
                    r["surprise"] = seen.get("surprise")
                    break
        if event and number(event.get("actual")):
            pre = consensus.get((sym, event["date"]))
            if (
                pre
                and not any(
                    h.get("bars", {}).get(sym, {}).get("split")
                    for h in history
                    if pre["observed"] < h["date"] <= day
                )
                and not r.get("split_today")
            ):
                r["pre_release"] = pre
                diff = event["actual"] - pre["mean"]
                if abs(pre["mean"]) > 0.001:
                    r["surprise"] = diff / abs(pre["mean"])
                if number(pre.get("std")) and pre["std"] > 0:
                    r["sue"] = diff / pre["std"]
        r["windows"] = event_windows(r, changes, benchmark)
        r["days_since_event"] = (
            sum(d > event["date"] for d in benchmark) if event else None
        )
        r["shock_days"] = len(
            shocks := [changes[d] for d in changes if semi.get(d, 0) < -0.03]
        )
        r["shock_return"] = mean(shocks) if len(shocks) >= 3 else None
        if event:
            for horizon, w in r["windows"].items():
                dates = sorted(d for d in benchmark if d <= w["end"])[-int(horizon) :]
                sector = sector_window(sym, stocks, dates, semi)
                if sector:
                    w.update(
                        vs_sector=w["total"] - sector[0],
                        basis=sector[1],
                        peers=sector[2],
                    )
                if w.get("drift_end"):
                    later = sorted(d for d in benchmark if d <= w["drift_end"])[
                        -int(horizon) :
                    ]
                    follow = sector_window(sym, stocks, later, semi)
                    if follow:
                        w.update(
                            drift_vs_sector=w["drift"] - follow[0],
                            drift_basis=follow[1],
                            drift_peers=follow[2],
                        )
        r["post_return"] = r["windows"].get("5", {}).get("drift")
        if sym in bars:
            bars[sym].update(close_verified=not r.get("quote_hold"))
    audit["lab"] = dict(
        estimates=sum(number(r.get("eps_forward")) for r in rows),
        revisions=sum("revision" in r for r in rows),
        next_consensus=sum(bool(r.get("next_consensus")) for r in rows),
        frozen_consensus=sum(bool(r.get("pre_release")) for r in rows),
        timed_spreads=sum(observed_spread(r) for r in rows),
        cost_holds=sum(r["trade_hold"] for r in rows),
        cost_assumptions=sum(r["cost_source"] == "ASSUMPTION" for r in rows),
        events=sum(bool(r.get("earnings_event")) for r in rows),
        windows={str(n): sum(str(n) in r["windows"] for r in rows) for n in (1, 5, 20)},
        op_count=sum(number(r.get("op_proxy")) for r in rows),
        sox_days=sum(v < -0.03 for _, v in sorted(semi.items())[-60:]),
        total=len(rows),
    )
