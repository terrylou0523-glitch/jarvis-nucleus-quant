"""Dated evidence for non-calendar reporters, ADRs and US closed-end funds."""

from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo
import gzip, json, math
import xml.etree.ElementTree as ET

DAY = date.fromisoformat
FORMS = {"10-Q", "10-K", "20-F", "40-F", "6-K"}
SEED = Path(__file__).parent / "reference/disclosures.json.gz"


def entries(company, day):
    r = company["filings"]["recent"]
    for form, end, filed, acc in zip(
        r["form"], r["reportDate"], r["filingDate"], r["accessionNumber"]
    ):
        if form in FORMS | {"NPORT-P"} and end and end <= filed <= day:
            yield dict(
                form=form, end=end, filed=filed, accession=acc, cik=int(company["cik"])
            )


def sec_url(item):
    acc = item["accession"]
    return f"https://www.sec.gov/Archives/edgar/data/{item['cik']}/{acc.replace('-', '')}/{acc}-index.html"


def fund_facts(xml, item):
    """Match fund, NAV identity and period before using a public N-PORT filing."""
    root = ET.fromstring(xml)

    def val(k):
        return root.findtext(".//{*}" + k)

    if (
        item["form"] != "NPORT-P"
        or val("submissionType") != "NPORT-P"
        or int(val("regCik")) != item["cik"]
        or val("repPdDate") != item["end"]
    ):
        raise ValueError("fund identity")
    assets, liabs, net = [float(val(k)) for k in ("totAssets", "totLiabs", "netAssets")]
    if not (
        net > 0
        and assets >= net
        and abs(assets - liabs - net) <= max(1, assets * 0.0001)
    ):
        raise ValueError("unbalanced fund")
    positions = [
        float(x.findtext("{*}valUSD")) for x in root.findall(".//{*}invstOrSec")
    ]
    if not positions or not all(map(math.isfinite, positions)):
        raise ValueError("holdings")
    longs = sorted([v for v in positions if v > 0], reverse=True)
    (monthly,) = root.findall(".//{*}monthlyTotReturn")
    changes = [float(monthly.get("rtn" + str(i))) / 100 for i in range(1, 4)]
    if not all(-1 <= r < 10 for r in changes):
        raise ValueError("return")
    return dict(
        **item,
        assets=assets,
        liabilities=liabs,
        net=net,
        positions=len(positions),
        top10=sum(longs[:10]) / sum(longs),
        quarter=math.prod(1 + x for x in changes) - 1,
        worst=min(changes),
        monthly=changes,
    )


def fund_score(facts, quote, day):
    """Research-only risk screen. No equity multiples or entry permissions."""
    if not facts or not quote.get("quote_time") or not day:
        return None
    stamp = datetime.fromtimestamp(quote["quote_time"], ZoneInfo("America/New_York"))
    if not (
        stamp.date().isoformat() == day
        and quote.get("currency") == "USD"
        and facts["end"] <= facts["filed"] <= day
        and (DAY(day) - DAY(facts["end"])).days <= 195
    ):
        return None
    if not all(
        (quote.get(k) or 0) > 0
        for k in ["price", "sma50", "sma200", "high52", "volume_3m", "prev_close"]
    ):
        return None
    price = quote["price"]
    if abs(price / quote["prev_close"] - 1) > 0.25:
        return None

    def clip(x):
        return min(1, max(0, x))

    # Bounded points for leverage, concentration, loss severity and market drawdown.
    liability = facts["liabilities"] / facts["assets"]
    drawdown = max(0, 1 - price / quote["high52"])
    parts = dict(
        liabilities=30 * clip(liability / 0.5),
        concentration=20 * facts["top10"],
        worst_month=20 * clip(-facts["worst"] / 0.15),
        drawdown=20 * clip(drawdown / 0.4),
        trend=5 * int(price < quote["sma50"])
        + 5 * int(quote["sma50"] < quote["sma200"]),
    )
    return dict(
        **facts,
        price=price,
        session=day,
        liability=liability,
        drawdown=drawdown,
        score=round(sum(parts.values()), 1),
        parts={k: round(v, 2) for k, v in parts.items()},
        url=sec_url(facts),
    )


def load_pack(session, ciks, root=None):
    """A historical pack must never be applied before observation or to a reassigned symbol."""
    if not session:
        return {}, {}
    results = {}
    for path in [SEED, root / "disclosures.json.gz" if root else None]:
        if not path or not path.exists():
            continue
        with gzip.open(path, "rt") as stream:
            data = json.load(stream)
        if data["session"] > session:
            continue
        for t, info in data["records"].items():
            if int(ciks.get(t) or info["cik"]) != info["cik"]:
                continue
            if (
                not info["end"] <= info["filed"] <= session
                or (DAY(session) - DAY(info["end"])).days > 195
            ):
                continue
            results[t] = dict(info, observed=data["session"])
    return (
        {t: v for t, v in results.items() if "rows" in v},
        {t: v for t, v in results.items() if v["form"] == "NPORT-P"},
    )


def evidence(item):
    return {**{k: v for k, v in item.items() if k != "rows"}, "url": sec_url(item)}


def replace_statements(result, item, day):
    """Use only matching USD price bars and a dated, non-stale disclosure."""
    if not result.daily_bars or result.daily_bars[-1]["trade_date"] != day:
        return False
    if (result.security or {}).get("currency") != "USD":
        return False
    current = item["rows"][0]
    if current["ticker"] != result.ticker or current["available_date"] > day:
        return False
    if any(
        s["period_end_date"] > current["period_end_date"]
        and (DAY(s["period_end_date"]) - DAY(current["period_end_date"])).days > 7
        and s.get("filing_date")
        and s.get("available_date") <= day
        for s in result.financials_pit
    ):
        return False
    # Keep the coherent statement set together. It is not a backfill for historical forecasts.
    result.financials_pit = [dict(s) for s in item["rows"]]
    return True


def eligible(item, issuer, session):
    """Another session must verify that there is no newer filing or interim event."""
    if not item or item["observed"] > session:
        return False
    if int(issuer.get("cik") or item["cik"]) != item["cik"]:
        return False
    if item["observed"] < session:
        if issuer.get("checked") != session or "events" not in issuer:
            return False
        if any(item["observed"] < date <= session for date, _ in issuer["events"]):
            return False
    return not any(
        filed <= session and (end > item["end"] or filed > item["observed"])
        for end, filed, _ in issuer.get("reports", [])
    )
