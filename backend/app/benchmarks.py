"""Independent reference series. Never replace an unavailable constituent with a winner."""

from datetime import datetime, time
from statistics import mean
from math import ceil, prod
from app.forward_research import ET


def market_momentum(candidates):
    """Rank *all* first-pass qualifiers before any provider downloads or forensic exclusions."""
    scores = {r["ticker"]: r.get("chg_52w_pct") for r in candidates}
    measured = sorted(
        ((v, t) for t, v in scores.items() if v is not None),
        key=lambda x: (-x[0], x[1]),
    )
    return dict(
        eligible=len(scores),
        measured=len(measured),
        top=[t for _, t in measured[: ceil(len(scores) / 10)]]
        if len(measured) == len(scores)
        else [],
    )


def total_return_pair(frame):
    if "Adj Close" not in frame or len(frame) < 2:
        return None
    prices = frame["Adj Close"].iloc[-2:]
    if not (prices > 0).all():
        return None
    return dict(
        start=prices.index[0].date().isoformat(),
        end=prices.index[1].date().isoformat(),
        factor=float(prices.iloc[-1] / prices.iloc[0]),
    )


def compare(history):
    """Illustrative, equal-dollar, next-open to close top decile with 10bp each way.
    The separate SPY series compounds matched adjusted-close returns, including dividends.
    Suppress any cumulative series with data gaps rather than dropping missed sessions.
    """
    start = next(
        (i for i, h in enumerate(history) if "universe_momentum" in h), len(history) - 1
    )
    spy = []
    momentum = []
    gaps = []
    for prev, today in zip(history, history[1:]):
        adj = today.get("spy_total") or {}
        day = today["date"]
        if adj.get("start") == prev["date"] and adj.get("end") == day:
            spy.append(adj["factor"])
        basket = prev.get("universe_momentum", {}).get("top", [])
        if not basket:
            continue
        if datetime.fromisoformat(prev["captured_at"]) >= datetime.combine(
            datetime.fromisoformat(day).date(), time(9, 30), ET
        ):
            gaps.append(dict(day=day, status="LATE_SIGNAL"))
            continue
        bars = today["bars"]
        missing = [
            t
            for t in basket
            if not bars.get(t, {}).get("open")
            or not bars[t].get("close")
            or bars[t].get("hold")
        ]
        if missing:
            gaps.append(dict(day=day, status="UNVERIFIED", symbols=missing))
            continue
        momentum.append(
            mean(bars[t]["close"] / bars[t]["open"] for t in basket) * 0.999 / 1.001
        )
    required = len(history) - 1

    def cumulative(factors, n):
        return (
            round(100 * (prod(factors) - 1), 4)
            if factors and len(factors) == n
            else None
        )

    return dict(
        spy_total_return_pct=cumulative(spy, required),
        spy_sessions=len(spy),
        required=required,
        momentum_since=history[start]["date"],
        universe_momentum_pct=cumulative(momentum, required - start),
        momentum_sessions=len(momentum),
        gaps=gaps,
        universe=history[-1].get("universe_momentum", {}),
        as_of=history[-1]["date"],
    )


def treasury_bill(day, market_rates):
    """Select the exact 13-week discount quote. A stale yield cannot earn carry."""
    import csv
    import httpx
    if not day:
        return None
    session = datetime.strptime(day, "%Y-%m-%d")
    year = session.year
    url = (
        "https://home.treasury.gov/resource-center/data-chart-center/interest-rates/"
        f"daily-treasury-rates.csv/{year}/all?type=daily_treasury_bill_rates"
        f"&field_tdr_date_value={year}&page&_format=csv"
    )
    try:
        response = httpx.get(url, timeout=8)
        response.raise_for_status()
        stamp = session.strftime("%m/%d/%Y")
        rows = csv.DictReader(response.text.lstrip("\ufeff").splitlines())
        rates = [float(r["13 WEEKS BANK DISCOUNT"]) for r in rows if r["Date"] == stamp]
        if len(rates) == 1 and 0 <= rates[0] < 30:
            return dict(date=day, discount_pct=rates[0], source="US_TREASURY_13W", url=url)
    except (httpx.HTTPError, csv.Error, KeyError, TypeError, ValueError):
        pass
    discount = market_rates.get(day)
    if isinstance(discount, (int, float)) and 0 <= discount < 30:
        return dict(date=day, discount_pct=discount, source="^IRX")
    return None
