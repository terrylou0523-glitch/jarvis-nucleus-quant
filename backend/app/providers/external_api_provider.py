from __future__ import annotations

import os
from datetime import datetime, timedelta
from typing import Any

import httpx

from app.db import compute_available_date
from app.providers.base import MarketDataProvider, ProviderFetchResult


def _map_sector(raw_sector: str | None) -> str:
    s = (raw_sector or "").strip()
    mapping = {
        "Technology": "Information Technology",
        "Financial Services": "Financials",
        "Financial": "Financials",
        "Consumer Cyclical": "Consumer Discretionary",
        "Consumer Defensive": "Consumer Staples",
        "Healthcare": "Health Care",
        "Basic Materials": "Materials",
        "Real Estate": "Real Estate",
        "Utilities": "Utilities",
        "Industrials": "Industrials",
        "Energy": "Energy",
        "Communication Services": "Communication Services",
    }
    return mapping.get(s, s or "Industrials")


class FMPProvider(MarketDataProvider):
    name = "fmp"

    def __init__(self, api_key: str | None = None) -> None:
        self.api_key = api_key or os.environ.get("FMP_API_KEY", "")

    def fetch_ticker(self, ticker: str) -> ProviderFetchResult:
        t = ticker.upper().strip()
        if not self.api_key:
            return ProviderFetchResult(ticker=t, success=False, source=self.name, message="Missing FMP_API_KEY")
        try:
            with httpx.Client(timeout=15.0) as client:
                def get(route,**params):
                    response=client.get("https://financialmodelingprep.com/stable/"+route,params=dict(symbol=t,apikey=self.api_key,**params))
                    response.raise_for_status()
                    payload=response.json()
                    if not isinstance(payload,list) or not payload or any(r.get("symbol")!=t for r in payload):
                        raise ValueError("Invalid FMP response")
                    return payload
                prof=get("profile")
                inc=get("income-statement",limit=5,period="annual")
                bal=get("balance-sheet-statement",limit=5,period="annual")
                cf=get("cash-flow-statement",limit=5,period="annual")
                hist=get("historical-price-eod/full")
            if not prof or not isinstance(prof, list):
                return ProviderFetchResult(ticker=t, success=False, source=self.name, message=f"FMP profile not found for {t}")
            p = prof[0]
            sec = {
                "ticker": t,
                "company_name": p.get("companyName") or t,
                "exchange": p.get("exchangeShortName") or "NASDAQ",
                "currency": p.get("currency") or "USD",
                "gics_sector": _map_sector(p.get("sector")),
                "gics_industry": p.get("industry") or "",
                "is_cyclical": 1 if _map_sector(p.get("sector")) in ("Energy", "Materials") else 0,
                "is_active": 1,
                "delisted_date": None,
            }

            bal_by_dt = {r.get("date"): r for r in (bal if isinstance(bal, list) else [])}
            cf_by_dt = {r.get("date"): r for r in (cf if isinstance(cf, list) else [])}
            fin_rows: list[dict[str, Any]] = []
            for r in (inc if isinstance(inc, list) else []):
                dt = r.get("date")
                if not dt:
                    continue
                b = bal_by_dt.get(dt, {})
                c = cf_by_dt.get(dt, {})
                if (not b or not c or p.get("currency")!="USD" or any(x.get("reportedCurrency")!="USD" for x in [r,b,c])
                    or not r.get("weightedAverageShsOutDil") or not r.get("revenue") or c.get("operatingCashFlow") is None):continue
                f_date = r.get("filingDate") or r.get("fillingDate") or r.get("acceptedDate")
                f_date = str(f_date)[:10] if f_date else None
                fin_rows.append({
                    "ticker": t,
                    "period_type": "FY",
                    "period_end_date": dt[:10],
                    "filing_date": f_date,
                    "available_date": compute_available_date(dt[:10], f_date),
                    "revenue": r.get("revenue") or 0.0,
                    "cost_of_revenue": r.get("costOfRevenue") or 0.0,
                    "gross_profit": r.get("grossProfit") or 0.0,
                    "sga_expense": r.get("sellingGeneralAndAdministrativeExpenses") or 0.0,
                    "depreciation_amort": r.get("depreciationAndAmortization") or 0.0,
                    "ebit": r.get("operatingIncome") or 0.0,
                    "ebitda": r.get("ebitda") or 0.0,
                    "interest_expense": abs(r.get("interestExpense") or 0.0),
                    "tax_expense": r.get("incomeTaxExpense") or 0.0,
                    "pretax_income": r.get("incomeBeforeTax") or 0.0,
                    "net_income": r.get("netIncome") or 0.0,
                    "cfo": c.get("operatingCashFlow") or 0.0,
                    "capex": abs(c.get("capitalExpenditure") or 0.0),
                    "stock_based_comp": c.get("stockBasedCompensation") or 0.0,
                    "dividends_paid": abs(c.get("dividendsPaid") or 0.0),
                    "share_repurchases": abs(c.get("commonStockRepurchased") or 0.0),
                    "ffo": None,
                    "cash_and_equiv": b.get("cashAndShortTermInvestments") or b.get("cashAndCashEquivalents") or 0.0,
                    "accounts_receivable": b.get("netReceivables") or 0.0,
                    "current_assets": b.get("totalCurrentAssets") or 0.0,
                    "ppe_net": b.get("propertyPlantEquipmentNet") or 0.0,
                    "total_assets": b.get("totalAssets") or 0.0,
                    "current_liabilities": b.get("totalCurrentLiabilities") or 0.0,
                    "short_term_debt": b.get("shortTermDebt") or 0.0,
                    "long_term_debt": b.get("longTermDebt") or 0.0,
                    "total_debt": b.get("totalDebt") or 0.0,
                    "total_liabilities": b.get("totalLiabilities") or 0.0,
                    "retained_earnings": b.get("retainedEarnings") or 0.0,
                    "preferred_stock": b.get("preferredStock") or 0.0,
                    "minority_interest": b.get("minorityInterest") or 0.0,
                    "shareholders_equity": b.get("totalStockholdersEquity") or 0.0,
                    "tangible_book_value": (b.get("totalStockholdersEquity") or 0.0) - (b.get("goodwillAndIntangibleAssets") or 0.0),
                    "shares_diluted": r.get("weightedAverageShsOutDil") or 1.0,
                })

            raw_bars = hist
            raw_bars = sorted(raw_bars, key=lambda x: x["date"])
            bars = []
            shares = fin_rows[0]["shares_diluted"] if fin_rows else 1.0
            beta = float(p.get("beta") or 1.0)
            if not fin_rows or len(raw_bars)<200:raise ValueError
            prices=[]
            volumes=[]
            for b in raw_bars:
                c = float(b.get("close") or 0.0)
                if not 0<b["low"]<=c<=b["high"] or b["volume"]<0:raise ValueError
                prices.append(c)
                volumes.append(c*b["volume"])
                bars.append({
                    "ticker": t,
                    "trade_date": b["date"][:10],
                    "open_price": float(b.get("open") or c),
                    "high_price": float(b.get("high") or c),
                    "low_price": float(b.get("low") or c),
                    "close_price": c,
                    "adj_close": float(b.get("adjClose") or c),
                    "volume": int(b.get("volume") or 0),
                    "market_cap": c * shares,
                    "avg_daily_vol_30d_usd": sum(volumes[-30:])/min(len(volumes),30),
                    "sma_200": sum(prices[-200:])/min(len(prices),200),
                    "momentum_6m": c/prices[max(0,len(prices)-127)]-1,
                    "momentum_6m_pct_rank": 50.0,
                    "beta_2y": beta,
                    "days_to_earnings": None,
                })
            return ProviderFetchResult(ticker=t, success=True, source=self.name, message=f"Fetched {t} via FMP PIT", security=sec, daily_bars=bars, financials_pit=fin_rows)
        except Exception as exc:
            return ProviderFetchResult(ticker=t, success=False, source=self.name, message="FMP 429" if getattr(getattr(exc,"response",None),"status_code",0)==429 else "FMP unavailable")


class EODHDProvider(MarketDataProvider):
    name = "eodhd"

    def __init__(self, api_key: str | None = None) -> None:
        self.api_key = api_key or os.environ.get("EODHD_API_KEY", "")

    def fetch_ticker(self, ticker: str) -> ProviderFetchResult:
        t = ticker.upper().strip()
        if not self.api_key:
            return ProviderFetchResult(ticker=t, success=False, source=self.name, message="Missing EODHD_API_KEY")
        try:
            start_dt = (datetime.utcnow() - timedelta(days=560)).strftime("%Y-%m-%d")
            with httpx.Client(timeout=15.0) as client:
                eod = client.get(f"https://eodhd.com/api/eod/{t}.US?from={start_dt}&api_token={self.api_key}&fmt=json").json()
                fund = client.get(f"https://eodhd.com/api/fundamentals/{t}.US?api_token={self.api_key}&fmt=json").json()
            gen = fund.get("General", {}) if isinstance(fund, dict) else {}
            sec = {
                "ticker": t,
                "company_name": gen.get("Name") or t,
                "exchange": gen.get("Exchange") or "US",
                "currency": gen.get("CurrencyCode") or "USD",
                "gics_sector": _map_sector(gen.get("Sector")),
                "gics_industry": gen.get("Industry") or "",
                "is_cyclical": 0,
                "is_active": 1,
                "delisted_date": None,
            }
            mcap_now = float(fund.get("Highlights", {}).get("MarketCapitalization") or 0.0)
            bars = []
            for b in (eod if isinstance(eod, list) else []):
                c = float(b.get("close") or 0.0)
                bars.append({
                    "ticker": t,
                    "trade_date": b["date"][:10],
                    "open_price": float(b.get("open") or c),
                    "high_price": float(b.get("high") or c),
                    "low_price": float(b.get("low") or c),
                    "close_price": c,
                    "adj_close": float(b.get("adjusted_close") or c),
                    "volume": int(b.get("volume") or 0),
                    "market_cap": mcap_now,
                    "avg_daily_vol_30d_usd": c * float(b.get("volume") or 0),
                    "sma_200": c,
                    "momentum_6m": 0.0,
                    "momentum_6m_pct_rank": 50.0,
                    "beta_2y": 1.0,
                    "days_to_earnings": None,
                })
            return ProviderFetchResult(ticker=t, success=bool(bars), source=self.name, message=f"Fetched {t} via EODHD", security=sec, daily_bars=bars, financials_pit=[])
        except Exception as exc:
            return ProviderFetchResult(ticker=t, success=False, source=self.name, message=f"EODHD fetch error: {exc}")


class PolygonProvider(MarketDataProvider):
    name = "polygon"

    def __init__(self, api_key: str | None = None) -> None:
        self.api_key = api_key or os.environ.get("POLYGON_API_KEY", "")

    def fetch_ticker(self, ticker: str) -> ProviderFetchResult:
        t = ticker.upper().strip()
        if not self.api_key:
            return ProviderFetchResult(ticker=t, success=False, source=self.name, message="Missing POLYGON_API_KEY")
        try:
            end_dt = datetime.utcnow().strftime("%Y-%m-%d")
            start_dt = (datetime.utcnow() - timedelta(days=560)).strftime("%Y-%m-%d")
            with httpx.Client(timeout=15.0) as client:
                ref = client.get(f"https://api.polygon.io/v3/reference/tickers/{t}?apiKey={self.api_key}").json()
                aggs = client.get(f"https://api.polygon.io/v2/aggs/ticker/{t}/range/1/day/{start_dt}/{end_dt}?adjusted=true&sort=asc&limit=5000&apiKey={self.api_key}").json()
            res = ref.get("results", {}) if isinstance(ref, dict) else {}
            sec = {
                "ticker": t,
                "company_name": res.get("name") or t,
                "exchange": res.get("primary_exchange") or "NASDAQ",
                "currency": "USD",
                "gics_sector": "Information Technology",
                "gics_industry": res.get("sic_description") or "",
                "is_cyclical": 0,
                "is_active": 1,
                "delisted_date": None,
            }
            mcap = float(res.get("market_cap") or 0.0)
            bars = []
            for b in aggs.get("results", []):
                dt = datetime.utcfromtimestamp(b["t"] / 1000.0).strftime("%Y-%m-%d")
                c = float(b["c"])
                bars.append({
                    "ticker": t,
                    "trade_date": dt,
                    "open_price": float(b["o"]),
                    "high_price": float(b["h"]),
                    "low_price": float(b["l"]),
                    "close_price": c,
                    "adj_close": c,
                    "volume": int(b.get("v") or 0),
                    "market_cap": mcap,
                    "avg_daily_vol_30d_usd": c * float(b.get("v") or 0),
                    "sma_200": c,
                    "momentum_6m": 0.0,
                    "momentum_6m_pct_rank": 50.0,
                    "beta_2y": 1.0,
                    "days_to_earnings": None,
                })
            return ProviderFetchResult(ticker=t, success=bool(bars), source=self.name, message=f"Fetched {t} via Polygon.io", security=sec, daily_bars=bars, financials_pit=[])
        except Exception as exc:
            return ProviderFetchResult(ticker=t, success=False, source=self.name, message=f"Polygon fetch error: {exc}")
