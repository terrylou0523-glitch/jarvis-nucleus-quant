"""Use as-filed SEC dollar flows for matching reports, never backdate a later restatement."""

from datetime import date, timedelta
import json
import math
from pathlib import Path
from app.filing_index import pace
from app.public_sources import download

TAGS = {
    "revenue": (
        "RevenueFromContractWithCustomerExcludingAssessedTax",
        "Revenues",
        "SalesRevenueNet",
    ),
    "net_income": ("NetIncomeLoss",),
    "cfo": ("NetCashProvidedByUsedInOperatingActivities",),
    "capex": (
        "PaymentsToAcquirePropertyPlantAndEquipment",
        "PaymentsToAcquireProductiveAssets",
    ),
    "stock_based_comp": ("ShareBasedCompensation",),
}


def days(a, b):
    return (date.fromisoformat(a) - date.fromisoformat(b)).days


def extract(raw, index, day):
    if int(raw["cik"]) != int(index["cik"]):
        raise ValueError("CIK mismatch")
    facts = raw["facts"]["us-gaap"]
    reports = sorted(
        [r for r in index["reports"] if r[1] <= day and r[2] in ("10-K", "10-Q")],
        reverse=True,
    )
    rows = []
    if not reports:
        return rows
    for end, filed, form in [r for r in reports if r == reports[0] or r[2] == "10-K"][
        :6
    ]:
        prev = next(
            (r for r in reports if r[2] == "10-K" and r[0] < end and r[1] < filed), None
        )
        if form == "10-Q" and not prev:
            continue
        fields = {}
        for name, tags in TAGS.items():
            for tag in tags:
                values = facts.get(tag, {}).get("units", {}).get("USD", [])

                def amount(stop, stamp, kind, start=None):
                    matches = {
                        (v["start"], v["val"])
                        for v in values
                        if v.get("end") == stop
                        and v.get("filed") == stamp
                        and v.get("form") == kind
                        and v.get("start")
                        and (
                            v["start"] == start
                            if start
                            else 330 <= days(stop, v["start"]) <= 380
                        )
                        and math.isfinite(v["val"])
                    }
                    return matches.pop() if len(matches) == 1 else (None, None)

                if form == "10-K":
                    _, value = amount(end, filed, form)
                else:
                    fy_start, annual = amount(*prev)
                    if not fy_start:
                        continue
                    start = (
                        date.fromisoformat(prev[0]) + timedelta(days=1)
                    ).isoformat()
                    _, current = amount(end, filed, form, start)
                    # The comparative YTD has to be from this same 10-Q.
                    prior = {
                        (v["end"], v["val"])
                        for v in values
                        if v.get("filed") == filed
                        and v.get("form") == form
                        and v.get("start") == fy_start
                        and abs(days(v["end"], fy_start) - days(end, start)) <= 7
                        and math.isfinite(v["val"])
                    }
                    if (
                        len(prior) != 1
                        or current is None
                        or not 70 <= days(end, start) <= 300
                    ):
                        continue
                    value = annual + current - prior.pop()[1]
                if value is not None:
                    fields[name] = value
                    break
        if (
            fields.get("revenue", 0) > 0
            and "cfo" in fields
            and "net_income" in fields
            and fields.get("capex", 0) >= 0
        ):
            rows.append(dict(end=end, filed=filed, form=form, fields=fields))
    return rows


def apply(result, rows, day):
    used = []
    if (result.security or {}).get("currency") != "USD":
        return used
    for st in result.financials_pit:
        for item in rows:
            if (
                item["filed"] > day
                or st.get("filing_date") != item["filed"]
                or abs(days(st["period_end_date"], item["end"])) > 7
            ):
                continue
            if item["form"] == "10-Q" and st["period_type"] != "TTM":
                continue
            fields = item["fields"]
            # Reject incompatible scales and issuer-specific revenue definitions.
            if not 0.98 <= st.get("revenue", 0) / fields["revenue"] <= 1.02:
                continue
            st.update(fields)
            if st.get("ffo") is not None:
                st["ffo"] = st["net_income"] + st["depreciation_amort"]
            used.append([item["end"], st["period_type"], sorted(fields)])
            break
    return used


def enrich(accepted, filings, day, root, services):
    path = root / "sec-flows.json" if root else None
    cache = json.loads(path.read_text()) if path and path.exists() else {}
    seed = Path(__file__).parent / "reference/sec-flows.json"
    if seed.exists():
        for t, v in json.loads(seed.read_text()).items():
            cache.setdefault(t, v)
    evidence = {}
    attempts = 0
    for t, result in accepted.items():
        index = filings.get(t, {})
        if (
            index.get("checked") != day
            or not index.get("cik")
            or result.daily_bars[-1]["trade_date"] != day
        ):
            continue
        reports = [r for r in index["reports"] if r[1] <= day]
        if not reports or max(reports)[2] not in ("10-Q", "10-K"):
            continue
        stamp = [int(index["cik"]), max(reports)]
        if cache.get(t, {}).get("stamp") != stamp:
            if attempts >= 120 or not services.reserve("SEC XBRL"):
                continue
            attempts += 1
            try:
                pace()
                raw = json.loads(
                    download(
                        f"https://data.sec.gov/api/xbrl/companyfacts/CIK{stamp[0]:010d}.json",
                        18000000,
                    )
                )
                rows = extract(raw, index, day)
                services.record("SEC XBRL", bool(rows))
                if not rows:
                    continue
                cache[t] = dict(stamp=stamp, rows=rows)
            except (
                OSError,
                ValueError,
                KeyError,
                TypeError,
                IndexError,
                AttributeError,
            ) as exc:
                services.record("SEC XBRL", False, getattr(exc, "code", None) == 429)
                continue
        used = apply(result, cache[t]["rows"], day)
        if used:
            evidence[t] = dict(cik=stamp[0], periods=used)
    if path:
        root.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(cache, separators=(",", ":")))
    services.stats["sec_equities"] = len(evidence)
    return evidence
