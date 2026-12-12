"""Build a compact supplemental input from dated SEC filings, ECB rates and statement pages.
Inputs are cached separately. No credentials or raw pages are copied into the bundle.
"""

from datetime import date, datetime, timedelta
import gzip, math, json, re, sys, html, collections
from pathlib import Path
import xml.etree.ElementTree as ET

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.disclosures import entries, fund_facts, DAY


def parse_statement(text, symbol):
    """Read numeric vectors only. Never execute third-party scripts."""
    if not re.search(r'ticker:"' + re.escape(symbol) + r'"', text):
        raise ValueError("symbol")

    def field(pattern):
        values = re.findall(pattern, text)
        if not values:
            raise ValueError(pattern)
        return values[-1]

    end = (
        datetime.strptime(field('lastTrailingDate:"([^"]+)"'), "%b %d, %Y")
        .date()
        .isoformat()
    )
    updated = field('lastUpdated:"([0-9-]+)"')
    currency = field("Financials in (?:millions|thousands|billions) ([A-Z]{3})")
    arrays = text.split("financialData:{", 1)[1].split("}", 1)[0]
    columns = dict(re.findall(r"(\w+):\[([^\]]*)\]", arrays))
    keys = json.loads("[" + columns.pop("datekey") + "]")
    if keys[0] != "TTM":
        raise ValueError("not trailing")
    result = {}
    for offset, key in enumerate(keys):
        row = {}
        for name, raw in columns.items():
            vals = raw.split(",")
            if offset >= len(vals):
                continue
            try:
                v = float(vals[offset])
            except ValueError:
                continue
            if math.isfinite(v):
                row[name] = v
        result[key] = row
    return end, updated, currency, result


SECONDARY_CURRENCIES = {"CLP", "COP", "PEN", "TWD", "KZT"}


def add_secondary_rates(table, quotes):
    # The alternate feed uses local units per USD, not USD per local unit.
    for row in quotes:
        ccy = row["quote"]
        rate = float(row["rate"])
        d = DAY(row["date"])
        if (
            row["base"] == "USD"
            and ccy in SECONDARY_CURRENCIES
            and d.weekday() < 5
            and math.isfinite(rate)
            and rate > 0
        ):
            table.setdefault(d.isoformat(), {}).setdefault(ccy, 1 / rate)


def fx_rates(path):
    table = {}
    for node in ET.parse(path).iter():
        if "time" not in node.attrib or node.get("time") < "2018-01-01":
            continue
        values = {x.get("currency"): float(x.get("rate")) for x in node}
        values["EUR"] = 1.0
        if values.get("USD"):
            table[node.get("time")] = {
                k: values["USD"] / v for k, v in values.items() if v > 0
            }
    extra = path.with_name("altfx")
    if extra.exists():
        add_secondary_rates(table, json.loads(extra.read_text()))
    return table


def conversion(rates, end, currency):
    if currency == "USD":
        return 1.0, 1.0
    start = (DAY(end) - timedelta(days=365)).isoformat()
    pairs = sorted(
        (k, m[currency]) for k, m in rates.items() if start < k <= end and currency in m
    )
    if len(pairs) < 220 or (DAY(end) - DAY(pairs[-1][0])).days > 6:
        raise ValueError("FX " + currency)
    return sum(v for k, v in pairs) / len(pairs), pairs[-1][1]


def proof_of_results(path, end):
    if not path.exists():
        return False
    text = html.unescape(re.sub("<[^>]+>", " ", path.read_text(errors="replace")))
    text = " ".join(text.lower().split())
    d = DAY(end)
    period = rf"{d.strftime('%b').lower()}[a-z.]*\s+0?{d.day},?\s+{d.year}|0?{d.day}\s+{d.strftime('%b').lower()}[a-z.]*\s+{d.year}"
    return bool(
        re.search(period, text)
        and re.search(
            "financial (?:statements|results)|results of operations|quarterly results|interim (?:report|condensed)|unaudited (?:consolidated|condensed)|net income",
            text,
        )
    )


def match(reports, end, updated, root, annual=False):
    relevant = [
        r
        for r in reports
        if r["form"]
        in (
            ("10-K", "40-F", "20-F")
            if annual
            else ("10-K", "10-Q", "40-F", "20-F", "6-K")
        )
    ]
    exact = [r for r in relevant if r["end"] == end]
    if exact:
        return min(
            exact,
            key=lambda r: (
                r["form"] == "6-K",
                abs((DAY(updated) - DAY(r["filed"])).days),
            ),
        )
    if annual:
        return None
    for r in sorted(relevant, key=lambda r: abs((DAY(updated) - DAY(r["filed"])).days)):
        if (
            r["form"] == "6-K"
            and end <= r["filed"]
            and abs((DAY(updated) - DAY(r["filed"])).days) <= 5
            and proof_of_results(root / "proof" / r["accession"], end)
        ):
            return dict(r, end=end, period_evidence="6-K text")
    return None


def statement(t, kind, item, observed, inc, bal, cf, flow, spot):
    def get(data, rate, *keys):
        for k in keys:
            if k in data:
                return round(data[k] * rate, 2)

    def income(*k):
        return get(inc, flow, *k)

    def balance(*k):
        return get(bal, spot, *k)

    def cash(*k):
        return get(cf, flow, *k)

    def magnitude(x):
        return abs(x) if x is not None else None

    assets = balance("assets")
    equity = balance("equity")
    liabilities = balance("liabilities")
    if not assets or assets <= 0 or equity is None:
        raise ValueError("assets")
    if liabilities is None:
        liabilities = round(assets - equity, 2)
    if abs(assets - liabilities - equity) > assets * 0.015 or liabilities < 0:
        raise ValueError("balance check")
    rev = income("revenue", "revenueAsReported", "revenueIns")
    shares = inc.get("sharesDiluted") or inc.get("sharesBasic")
    if not rev or rev <= 0:
        raise ValueError("revenue")
    if (
        not shares
        or shares <= 0
        or cash("ncfo") is None
        or income("netinc", "netinccmn") is None
    ):
        raise ValueError("shares, CFO or earnings")
    if "netIncomeCF" in cf and abs(
        cf["netIncomeCF"] - inc.get("netinc", inc.get("netinccmn"))
    ) * flow > max(rev * 0.1, assets * 0.02):
        raise ValueError("earnings reconciliation")
    return dict(
        ticker=t,
        period_type=kind,
        period_end_date=item["end"],
        filing_date=item["filed"],
        available_date=observed,
        revenue=rev,
        cost_of_revenue=income("cor"),
        gross_profit=income("gp"),
        sga_expense=income("sgna"),
        depreciation_amort=cash("totalDepAmorCF")
        if "totalDepAmorCF" in cf
        else income("depAmorEbitda"),
        ebit=income("ebit", "opinc"),
        ebitda=income("ebitda"),
        interest_expense=magnitude(income("interestExpense")),
        tax_expense=income("taxexp"),
        pretax_income=income("pretax"),
        net_income=income("netinc", "netinccmn"),
        cfo=cash("ncfo"),
        capex=magnitude(cash("capex")),
        stock_based_comp=cash("sbcomp"),
        dividends_paid=magnitude(cash("commonDividendCF")),
        share_repurchases=magnitude(cash("commonRepurchased")),
        ffo=None,
        cash_and_equiv=balance("totalcash", "cashneq"),
        accounts_receivable=balance("accountsReceivable", "receivables"),
        current_assets=balance("assetsc"),
        ppe_net=balance("netPPE"),
        total_assets=assets,
        current_liabilities=balance("currentLiabilities"),
        short_term_debt=balance("debtc"),
        long_term_debt=balance("debtnc"),
        total_debt=balance("debt"),
        total_liabilities=liabilities,
        retained_earnings=balance("retearn"),
        preferred_stock=balance("preferredStock"),
        minority_interest=balance("minorityInterestBS"),
        shareholders_equity=equity,
        tangible_book_value=balance("tangibleBookValue"),
        shares_diluted=shares,
    )


def company_rows(root, t, day, reports, rates):
    inputs = [
        parse_statement((root / "stmt" / (t + "." + key)).read_text(), t)
        for key in "ibc"
    ]
    end, updated, ccy, _ = inputs[0]
    if any(i[0] != end or i[2] != ccy or not end <= i[1] <= day for i in inputs):
        raise ValueError("cross-statement mismatch")
    if not 0 <= (DAY(day) - DAY(end)).days <= 195:
        raise ValueError("aged")
    if any(
        r["form"] in ("10-K", "10-Q", "20-F", "40-F") and r["end"] > end
        for r in reports
    ):
        raise ValueError("newer filing")
    item = match(reports, end, updated, root)
    if not item:
        raise ValueError("no filing")
    flow, spot = conversion(rates, end, ccy)
    annual = item["form"] in ("10-K", "20-F", "40-F")
    rows = [
        statement(
            t,
            "FY" if annual else "TTM",
            item,
            day,
            *[i[3]["TTM"] for i in inputs],
            flow,
            spot,
        )
    ]
    for k in sorted(
        set.intersection(*[set(i[3]) for i in inputs]) - {"TTM"}, reverse=True
    ):
        if k >= end:
            continue
        other = match(reports, k, updated, root, True)
        if not other:
            continue
        try:
            rows.append(
                statement(
                    t,
                    "FY",
                    other,
                    day,
                    *[i[3][k] for i in inputs],
                    *conversion(rates, k, ccy),
                )
            )
        except ValueError:
            continue
    return dict(
        **item,
        updated=updated,
        currency=ccy,
        fx_source="Frankfurter"
        if ccy in SECONDARY_CURRENCIES
        else ("ECB" if ccy != "USD" else None),
        flow_fx=flow,
        spot_fx=spot,
        rows=rows,
    )


def build(root, day, path):
    rates = fx_rates(root / "fx2")
    records = {}
    errors = {}
    for p in sorted((root / "sub").glob("*")):
        t = p.name
        company = json.loads(p.read_text())
        if t not in company.get("tickers", []):
            errors[t] = "issuer"
            continue
        reports = list(entries(company, day))
        fund = next((v for v in reports if v["form"] == "NPORT-P"), None)
        try:
            if fund:
                if (DAY(day) - DAY(fund["end"])).days > 195:
                    raise ValueError("aged fund")
                records[t] = fund_facts((root / "nports" / t).read_bytes(), fund)
            else:
                records[t] = company_rows(root, t, day, reports, rates)
        except (
            ValueError,
            KeyError,
            IndexError,
            OSError,
            TypeError,
            ET.ParseError,
        ) as e:
            errors[t] = "missing" if isinstance(e, OSError) else str(e)
    print(
        len(records),
        collections.Counter(i["form"] for i in records.values()),
        collections.Counter(errors.values()),
    )
    (root / "errors.json").write_text(json.dumps(errors))
    path.write_bytes(
        gzip.compress(
            json.dumps(
                dict(session=day, records=records),
                allow_nan=False,
                separators=(",", ":"),
            ).encode(),
            mtime=0,
        )
    )


if __name__ == "__main__":
    build(Path(sys.argv[1]), sys.argv[2], Path(sys.argv[3]))
