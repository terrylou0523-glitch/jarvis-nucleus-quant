"""Locked unlevered ETF rules. A close can only inform a later opening."""

from functools import lru_cache
from pathlib import Path
import json
import math
from statistics import stdev

CANDIDATES = tuple("ABCDE")
BASELINES = ("SPY", "BALANCED", "NO_STOCKS_BEAR")
REFERENCE = Path(__file__).parent / "reference" / "regime_v4.json"


@lru_cache(maxsize=1)
def report():
    return json.loads(REFERENCE.read_text())


def trend(last, average, prior, band):
    if last > average * (1 + band):
        return True
    if last <= average * (1 - band):
        return False
    return prior


def weights(name, bull, bond):
    """SPY, QQQ, IEF, Treasury bills. All weights sum to one."""
    if name == "SPY":
        return (1.0, 0.0, 0.0, 0.0)
    if name == "BALANCED":
        return (0.5, 0.5, 0.0, 0.0)
    if bull:
        growth = (
            0.5 if name in ("A", "NO_STOCKS_BEAR") else 1.0 if name == "C" else 0.75
        )
        return (1 - growth, growth, 0.0, 0.0)
    if name == "NO_STOCKS_BEAR":
        return (0.0, 0.0, 0.0, 1.0)
    fixed_income = 0.75 if name in ("D", "E") and bond else 0.0
    return (0.25, 0.0, fixed_income, 0.75 - fixed_income)


def regime_signal(spy, ief, day, name):
    """Use complete adjusted sessions, including enough history to exit a neutral band."""
    dates = sorted(d for d in spy if d <= day)
    if len(dates) < 200 or dates[-1] != day:
        return None
    bull = None
    for end in range(len(dates), 199, -1):
        avg = math.fsum(spy[d] for d in dates[end - 200 : end]) / 200
        if end == len(dates):
            current = avg
        bull = trend(spy[dates[end - 1]], avg, None, 0.01 if name == "E" else 0)
        if bull is not None:
            break
    if bull is None:
        return None
    bond = None
    if all(d in ief for d in dates[-100:]):
        bond = ief[day] > math.fsum(ief[d] for d in dates[-100:]) / 100
    ok = bull or name not in ("D", "E") or bond is not None
    return dict(
        day=day,
        rule=name,
        side="BULL" if bull else "BEAR",
        close=round(spy[day], 4),
        sma200=round(current, 4),
        bond_above=bond,
        target=weights(name, bull, bond) if ok else None,
    )


def defensive_ok(returns, spy_changes, day):
    """Last 60 consecutive aligned daily returns. No gaps or forward-filled prices."""
    dates = sorted(d for d in spy_changes if d <= day)[-60:]
    if len(dates) != 60 or dates[-1] != day or not all(d in returns for d in dates):
        return False
    stock = [round(returns[d], 7) for d in dates]
    benchmark = [spy_changes[d] for d in dates]
    return stdev(stock) <= stdev(benchmark) and math.prod(
        1 + r for r in stock
    ) > math.prod(1 + r for r in benchmark)


def etf_factors(frames, day):
    """Snapshot return ratios only, so later dividend adjustments never reprice earlier marks."""
    legs = []
    previous = None
    for frame in frames:
        if (
            frame is None
            or len(frame) < 2
            or not {"Adj Close", "Open", "Close"}.issubset(frame.columns)
        ):
            return None
        start, end = (d.date().isoformat() for d in frame.index[-2:])
        if end != day or previous not in (None, start):
            return None
        previous = start
        prev, cur = frame["Adj Close"].iloc[-2:]
        op = frame["Open"].iloc[-1]
        px = frame["Close"].iloc[-1]
        if not all(math.isfinite(x) and x > 0 for x in (prev, cur, op, px)):
            return None
        legs.append((float(op * cur / px / prev), float(px / op)))
    return dict(
        previous=previous, overnight=[x[0] for x in legs], intraday=[x[1] for x in legs]
    )


def etf_forward(history, cost=10):
    """Separately track the research ETF basket from the first frozen v4 observation."""
    from datetime import datetime, time
    from zoneinfo import ZoneInfo

    timed = [h for h in history if h.get("version", 2) >= 4 and h.get("archive")]
    if not timed:
        return dict(status="PENDING", sessions=0)
    side = None
    values = [0.0, 0.0, 0.0, 1.0]
    rate = 0.0
    moves = 0
    last = timed[0]["date"]
    for prior, h in zip(timed, timed[1:]):
        f = h.get("etf_factors")
        signal = prior.get("market_signal") or {}
        opening = datetime.combine(
            datetime.fromisoformat(h["date"]).date(),
            time(9, 30),
            ZoneInfo("America/New_York"),
        )
        days = (opening.date() - datetime.fromisoformat(last).date()).days
        if (
            not f
            or f["previous"] != last
            or not 0 < days <= 7
            or not signal.get("target")
            or not prior.get("regime_verified")
            or signal.get("day") != last
            or datetime.fromisoformat(prior["captured_at"]) >= opening
        ):
            return dict(
                status="DATA_HOLD", as_of=last, missing=h["date"], sessions=moves
            )
        for i in range(3):
            values[i] *= f["overnight"][i]
        values[3] *= 1 + days * rate / (360 - 91 * rate)
        target = signal["target"]
        if target != side or h["date"][:7] != last[:7]:
            nav = sum(values)
            fee = 0.0
            for _ in range(7):
                fee = (
                    sum(abs((nav - fee) * target[i] - values[i]) for i in range(3))
                    * cost
                    / 10000
                )
            values = [(nav - fee) * w for w in target]
        for i in range(3):
            values[i] *= f["intraday"][i]
        side = target
        bill = prior.get("etf_discount")
        rate = (
            bill["pct"] / 100
            if bill
            and 0
            <= (opening.date() - datetime.fromisoformat(bill["day"]).date()).days
            <= 7
            else 0.0
        )
        last = h["date"]
        moves += 1
    return dict(
        status="TRACKING" if moves else "PENDING",
        as_of=last,
        sessions=moves,
        net_pct=100 * (sum(values) - 1),
        weights=[v / sum(values) for v in values],
    )
