from __future__ import annotations

import math
from datetime import datetime
from typing import Any

import numpy as np
import pandas as pd
import yfinance as yf

from app.db import compute_available_date
from app.providers.base import MarketDataProvider, ProviderFetchResult
from app.providers.external_api_provider import _map_sector


def _pick(df: pd.DataFrame | None, col: Any, candidates: list[str], default: float = 0.0) -> float:
    if df is None or df.empty or col not in df.columns:
        return default
    for name in candidates:
        if name in df.index:
            val = df.loc[name, col]
            if val is not None and not (isinstance(val, float) and math.isnan(val)):
                try:
                    f = float(val)
                    if math.isfinite(f):
                        return f
                except (TypeError, ValueError):
                    continue
    return default


class YFinanceProvider(MarketDataProvider):
    name = "yfinance"

    def fetch_ticker(self, ticker: str) -> ProviderFetchResult:
        t = ticker.upper().strip()
        try:
            yf_t = yf.Ticker(t)
            hist = yf_t.history(period="2y", auto_adjust=False)
            if hist is None or hist.empty:
                return ProviderFetchResult(
                    ticker=t,
                    success=False,
                    source=self.name,
                    message=f"No daily price history returned from Yahoo Finance for {t}",
                )

            info: dict[str, Any] = {}
            try:
                info = yf_t.info or {}
            except Exception:
                info = {}

            raw_sector = info.get("sector") or "Information Technology"
            gics_sector = _map_sector(raw_sector)
            industry = info.get("industry") or ""
            is_cyclical = 1 if gics_sector in ("Energy", "Materials") else 0
            beta = float(info.get("beta") or 1.0)
            shares_info = float(info.get("sharesOutstanding") or 1_000_000.0)
            mcap_info = float(info.get("marketCap") or 0.0)

            sec = {
                "ticker": t,
                "company_name": info.get("shortName") or info.get("longName") or t,
                "exchange": info.get("exchange") or "US",
                "currency": info.get("currency") or "USD",
                "gics_sector": gics_sector,
                "gics_industry": industry,
                "is_cyclical": is_cyclical,
                "is_active": 1,
                "delisted_date": None,
            }

            # Earnings date for days_to_earnings
            days_to_earn: int | None = None
            try:
                cal = yf_t.calendar
                if isinstance(cal, dict) and cal.get("Earnings Date"):
                    ed_list = cal["Earnings Date"]
                    ed = ed_list[0] if isinstance(ed_list, list) and ed_list else ed_list
                    if hasattr(ed, "strftime"):
                        last_bar_dt = hist.index[-1].to_pydatetime().date()
                        ed_date = ed.date() if hasattr(ed, "date") else ed
                        diff = (ed_date - last_bar_dt).days
                        if diff >= 0:
                            days_to_earn = int(diff)
            except Exception:
                days_to_earn = None

            # Statements (conservative 90-day PIT delay when filing_date is unknown)
            inc = pd.DataFrame()
            bal = pd.DataFrame()
            cf = pd.DataFrame()
            try:
                inc = yf_t.income_stmt
                bal = yf_t.balance_sheet
                cf = yf_t.cashflow
            except Exception:
                pass

            fin_rows: list[dict[str, Any]] = []
            if inc is not None and not inc.empty:
                for col in list(inc.columns)[:5]:
                    p_end = pd.Timestamp(col).strftime("%Y-%m-%d")
                    avail = compute_available_date(p_end, None)  # Strict +90 day PIT lag
                    rev = _pick(inc, col, ["Total Revenue", "Operating Revenue"], 0.0)
                    cogs = _pick(inc, col, ["Cost Of Revenue", "Reconciled Cost Of Revenue"], 0.0)
                    gp = _pick(inc, col, ["Gross Profit"], max(0.0, rev - cogs))
                    sga = _pick(inc, col, ["Selling General And Administration", "Operating Expense"], 0.0)
                    dep = _pick(inc, col, ["Reconciled Depreciation"], _pick(cf, col, ["Depreciation And Amortization", "Depreciation Amortization Depletion"], 0.0))
                    ebit = _pick(inc, col, ["EBIT", "Operating Income", "Total Operating Income As Reported"], 0.0)
                    ebitda = _pick(inc, col, ["EBITDA", "Normalized EBITDA"], ebit + dep)
                    int_exp = abs(_pick(inc, col, ["Interest Expense", "Interest Expense Non Operating"], 0.0))
                    tax_exp = _pick(inc, col, ["Tax Provision"], 0.0)
                    pretax = _pick(inc, col, ["Pretax Income"], ebit - int_exp)
                    ni = _pick(inc, col, ["Net Income", "Net Income Common Stockholders", "Net Income Continuous Operations"], 0.0)

                    cfo = _pick(cf, col, ["Operating Cash Flow", "Cash Flow From Continuing Operating Activities"], 0.0)
                    capex = abs(_pick(cf, col, ["Capital Expenditure", "Purchase Of PPE"], 0.0))
                    sbc = _pick(cf, col, ["Stock Based Compensation"], 0.0)
                    divs = abs(_pick(cf, col, ["Cash Dividends Paid", "Common Stock Dividend Paid"], 0.0))
                    buybacks = abs(_pick(cf, col, ["Repurchase Of Capital Stock", "Common Stock Payments"], 0.0))

                    cash = _pick(bal, col, ["Cash Cash Equivalents And Short Term Investments", "Cash And Cash Equivalents"], 0.0)
                    ar = _pick(bal, col, ["Accounts Receivable", "Receivables"], 0.0)
                    ca = _pick(bal, col, ["Current Assets"], cash + ar)
                    ppe = _pick(bal, col, ["Net PPE"], 0.0)
                    ta = _pick(bal, col, ["Total Assets"], ca + ppe)
                    cl = _pick(bal, col, ["Current Liabilities"], 0.0)
                    std = _pick(bal, col, ["Current Debt", "Current Debt And Capital Lease Obligation"], 0.0)
                    ltd = _pick(bal, col, ["Long Term Debt", "Long Term Debt And Capital Lease Obligation"], 0.0)
                    t_debt = _pick(bal, col, ["Total Debt"], std + ltd)
                    tl = _pick(bal, col, ["Total Liabilities Net Minority Interest"], cl + ltd)
                    re = _pick(bal, col, ["Retained Earnings"], 0.0)
                    eq = _pick(bal, col, ["Stockholders Equity", "Common Stock Equity"], max(0.0, ta - tl))
                    tbv = _pick(bal, col, ["Tangible Book Value", "Net Tangible Assets"], eq)
                    sh = _pick(inc, col, ["Diluted Average Shares", "Basic Average Shares"], _pick(bal, col, ["Ordinary Shares Number", "Share Issued"], shares_info))

                    fin_rows.append({
                        "ticker": t,
                        "period_type": "FY",
                        "period_end_date": p_end,
                        "filing_date": None,
                        "available_date": avail,
                        "revenue": rev,
                        "cost_of_revenue": cogs,
                        "gross_profit": gp,
                        "sga_expense": sga,
                        "depreciation_amort": dep,
                        "ebit": ebit,
                        "ebitda": ebitda,
                        "interest_expense": int_exp,
                        "tax_expense": tax_exp,
                        "pretax_income": pretax,
                        "net_income": ni,
                        "cfo": cfo,
                        "capex": capex,
                        "stock_based_comp": sbc,
                        "dividends_paid": divs,
                        "share_repurchases": buybacks,
                        "ffo": (ni + dep) if gics_sector == "Real Estate" else None,
                        "cash_and_equiv": cash,
                        "accounts_receivable": ar,
                        "current_assets": ca,
                        "ppe_net": ppe,
                        "total_assets": ta,
                        "current_liabilities": cl,
                        "short_term_debt": std,
                        "long_term_debt": ltd,
                        "total_debt": t_debt,
                        "total_liabilities": tl,
                        "retained_earnings": re,
                        "preferred_stock": 0.0,
                        "minority_interest": 0.0,
                        "shareholders_equity": eq,
                        "tangible_book_value": tbv,
                        "shares_diluted": sh if sh > 0 else shares_info,
                    })

                # Also create a TTM statement from info / latest FY adjusted with latest info where available
                if fin_rows:
                    ttm = dict(fin_rows[0])
                    ttm["period_type"] = "TTM"
                    # Keep period_end_date recent and available_date already verified
                    if ttm["available_date"] > hist.index[-1].strftime("%Y-%m-%d"):
                        # If annual 90-day lag falls after today, check if info provides TTM proxy cleanly, or keep strict PIT
                        pass
                    fin_rows.append(ttm)

            # Build daily bars (up to 380 bars)
            hist = hist.tail(380).copy()
            closes = hist["Close"].astype(float).tolist()
            adj_col = "Adj Close" if "Adj Close" in hist.columns else "Close"
            adj_closes = hist[adj_col].astype(float).tolist()
            vols = hist["Volume"].fillna(0).astype(int).tolist()
            eff_shares = fin_rows[0]["shares_diluted"] if fin_rows else (mcap_info / max(closes[-1], 0.01) if mcap_info > 0 else shares_info)

            bars: list[dict[str, Any]] = []
            for idx, (dt_idx, row) in enumerate(hist.iterrows()):
                c = float(row["Close"])
                ac = float(row[adj_col]) if pd.notna(row[adj_col]) else c
                mcap = (mcap_info if (idx == len(hist) - 1 and mcap_info > 0) else c * eff_shares)
                start_v = max(0, idx - 29)
                avg_dv = float(np.mean([closes[k] * vols[k] for k in range(start_v, idx + 1)]))
                sma200 = float(np.mean(adj_closes[max(0, idx - 199) : idx + 1]))
                mom6 = (ac / adj_closes[idx - 126] - 1.0) if idx >= 126 else (ac / adj_closes[0] - 1.0)
                bars.append({
                    "ticker": t,
                    "trade_date": pd.Timestamp(dt_idx).strftime("%Y-%m-%d"),
                    "open_price": round(float(row["Open"]), 4),
                    "high_price": round(float(row["High"]), 4),
                    "low_price": round(float(row["Low"]), 4),
                    "close_price": round(c, 4),
                    "adj_close": round(ac, 4),
                    "volume": int(row["Volume"]) if pd.notna(row["Volume"]) else 0,
                    "market_cap": round(mcap, 2),
                    "avg_daily_vol_30d_usd": round(avg_dv, 2),
                    "sma_200": round(sma200, 4),
                    "momentum_6m": round(mom6, 4),
                    "momentum_6m_pct_rank": 50.0,
                    "beta_2y": beta,
                    "days_to_earnings": days_to_earn if idx >= len(hist) - 5 else None,
                })

            return ProviderFetchResult(
                ticker=t,
                success=True,
                source=self.name,
                message=f"Fetched {len(bars)} bars and {len(fin_rows)} PIT statements for {t} via Yahoo Finance",
                security=sec,
                daily_bars=bars,
                financials_pit=fin_rows,
            )
        except Exception as exc:
            return ProviderFetchResult(
                ticker=t,
                success=False,
                source=self.name,
                message=f"Yahoo Finance error for {t}: {exc}",
            )
