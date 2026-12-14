"""Public filing excerpts, dated research notes and guidance. No generated numbers."""

from datetime import date
import re

# Exact issuer, period and accession required. Retire the note on a new filing.
REPORTS = {
    "AAPL": (
        "000032019326000026",
        "2026-09-26",
        "服務收入佔 25.8%，貢獻 40.2% 毛利。服務毛利率 76.2%，產品 39.3%。",
        "對照每部裝置服務收入與付費轉換率。抽成受壓或服務毛利率回落會削弱議價能力假設。",
    ),
    "KLAC": (
        "000031920126000034",
        "2026-09-30",
        "服務收入佔 20.6%，按年增 14.2%。中國收入佔比降至 34.5%，金額仍上升。",
        "比較每台設備服務收入、續約率與晶圓廠資本開支，分辨技術優勢和設備週期。",
    ),
    "NVDA": (
        "000104581026000101",
        "2026-10-25",
        "數據中心佔收入約 92.9%。季長由 13 週增至 14 週，須另看每週毛利。",
        "新平台量產若持續壓低毛利，或大客戶改用自研晶片，便要重估平台議價能力。",
    ),
}


def issuer_note(ticker, docs, as_of):
    if ticker not in REPORTS or not docs:
        return None
    accession, period, kpi, challenge = REPORTS[ticker]
    doc = docs[0]
    if (
        doc.get("period") != period
        or "/" + accession + "/" not in doc["url"]
        or not 0
        <= (date.fromisoformat(as_of) - date.fromisoformat(doc["date"])).days
        <= 135
    ):
        return None
    note = dict(
        period=period, filed=doc["date"], url=doc["url"], kpi=kpi, challenge=challenge
    )
    if ticker == "NVDA" and "2026-11-17" <= as_of <= "2027-01-31":
        note["guidance"] = dict(
            source="https://nvidianews.nvidia.com/news/nvidia-announces-financial-results-for-third-quarter-fiscal-2027",
            released="2026-11-17",
            revenue_usd_bn=130,
            tolerance=0.03,
            margin_low=0.71,
            margin_high=0.72,
            sales_growth=130 / 115.8 - 1,
            weekly_sales=130 / 14 / (115.8 / 13) - 1,
            weekly_profit=130 * 0.715 / 14 / (115.8 * 0.748 / 13) - 1,
            profit_range=[
                130 * 0.97 * 0.71 / 14 / (115.8 * 0.748 / 13) - 1,
                130 * 1.03 * 0.72 / 14 / (115.8 * 0.748 / 13) - 1,
            ],
        )
    return note


def guidance_excerpt(text):
    # Avoid confusing boilerplate forward-looking risk disclosures with guidance.
    lines = re.split(r"(?<=[.!?])\s+|\n+", text)
    return next(
        (
            s.strip()
            for s in lines
            if 35 < len(s) < 700
            and re.search(
                r"outlook|guidance|expect(?:s|ed)?\b|forecast|anticipate", s, re.I
            )
            and re.search(r"revenue|net sales|gross margin|earnings per share", s, re.I)
            and re.search(r"(?:\$\s*\d|\d\s*%)", s)
            and not re.search(
                "litigation|no obligation|safe harbor|actual results may", s, re.I
            )
        ),
        None,
    )


def filing_watch(documents):
    if not documents:
        return []
    doc = documents[0]
    found = []
    for line in (doc.get("excerpt") or "").splitlines():
        if re.search(
            r"lawsuit|litigation|indemni|infring|competition|legal proceedings|disrupt|risks?\b|could adversely|concentration|substitut",
            line,
            re.I,
        ):
            role = "RISK"
        elif re.search(
            r"retention|installed base|recurring|pricing power|market share|switching costs|network effects|subscriptions?",
            line,
            re.I,
        ):
            role = "BUSINESS"
        elif re.search(
            r"proprietary|patents?|intellectual property|know-how|technology platform",
            line,
            re.I,
        ):
            role = "TECH"
        else:
            continue
        found.append(dict(role=role, quote=line, url=doc["url"], date=doc["date"]))
    return found


def challenge(row, annual):
    flags = []
    if row.get("quote_hold") or row.get("financial_hold"):
        flags.append("報價或財務資料待核實，暫緩判斷。")
    if (row.get("p_iv") or 0) > 1:
        flags.append("市價高於基準估值。需要甚麼增長及毛利率才能支持溢價？")
    if len(annual) >= 2:
        a, b = annual[:2]
        if all(
            (r.get("revenue") or 0) > 0 and r.get("gross_profit") is not None
            for r in (a, b)
        ):
            if a["gross_profit"] / a["revenue"] < b["gross_profit"] / b["revenue"]:
                flags.append("年度毛利率收縮。核對成本、產品組合及定價能力。")
        if (row.get("earnings_growth") or 0) > 0 and not row.get("cashflow_growing"):
            flags.append("盈利增長未獲正數且增長的營運現金流確認。核對應收賬及存貨。")
    return flags or [
        "還需比較同行毛利率、客戶留存及新投入資本回報，才可評估優勢能否持續。"
    ]
