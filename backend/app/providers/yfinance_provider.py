from __future__ import annotations

import math
import re
from datetime import datetime
from functools import lru_cache
from typing import Any

import numpy as np
import pandas as pd
import yfinance as yf

from app.daily_close import complete_close
from app.db import compute_available_date
from app.providers.base import MarketDataProvider, ProviderFetchResult
from app.providers.external_api_provider import _map_sector
from app.screen_metadata import same_session_info
from app.scan_clock import last_close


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


def _trailing_statements(ticker):
    balance = ticker.quarterly_balance_sheet
    income = ticker.ttm_income_stmt
    cashflow = ticker.ttm_cash_flow
    matched = income.columns.intersection(cashflow.columns).intersection(balance.columns)
    matched = matched.sort_values(ascending=False)
    original = (income[matched], balance, cashflow[matched])
    if len(matched) and matched[0] >= balance.columns.max():
        return original
    # A valid but stale TTM may coexist with a newer complete quarterly set.
    try:
        income = ticker.quarterly_income_stmt
        cashflow = ticker.quarterly_cashflow
    except (AttributeError, KeyError, ValueError, OSError):
        return original
    dates = income.columns.intersection(cashflow.columns).sort_values(ascending=False)
    dates = dates[dates <= balance.columns.max()][:4] if len(balance.columns) else dates[:0]
    if len(dates) != 4 or dates[0] not in balance.columns or any(
        not 70 <= (a - b).days <= 110 for a, b in zip(dates, dates[1:])
    ):
        return original
    if len(matched) and dates[0] <= matched[0]:
        return original
    trailing = income[dates].sum(axis=1, min_count=4)
    for field in ("Diluted Average Shares", "Basic Average Shares"):
        if field in trailing:
            trailing[field] /= 4
    flows = cashflow[dates].sum(axis=1, min_count=4)
    if (not any(pd.notna(trailing.get(k)) and trailing[k] > 0
                for k in ("Total Revenue", "Operating Revenue"))
            or not pd.notna(flows.get("Operating Cash Flow"))):
        return original
    if len(matched):
        # Retain valid older periods if a component of the new row fails validation.
        return (pd.concat([trailing.to_frame(dates[0]), original[0]], axis=1),
                balance, pd.concat([flows.to_frame(dates[0]), original[2]], axis=1))
    return trailing.to_frame(dates[0]), balance, flows.to_frame(dates[0])


@lru_cache(maxsize=4)
def _benchmark_returns(session_date):
    try:
        bars = yf.Ticker("SPY").history(period="2y",auto_adjust=True)
        prices = bars["Close"].copy()
        prices.index = prices.index.normalize().tz_localize(None)
        return prices.pct_change()
    except Exception:
        return pd.Series(dtype=float)


def _reusable_prices(old):
    # The overlapping last row is replaced by the provider. If an earlier
    # cached candle is inconsistent, use the normal full history request
    # instead of repeatedly carrying a bad prefix through incremental scans.
    for candle in old[-126:-1]:
        try:
            op, hi, lo, close, adjusted = (
                float(candle[k]) for k in
                ("open_price", "high_price", "low_price", "close_price", "adj_close")
            )
        except (TypeError, KeyError, ValueError):
            return False
        if not all(math.isfinite(x) and x > 0 for x in (op, hi, lo, close, adjusted)):
            return False
        if not lo <= min(op, close) <= max(op, close) <= hi:
            return False
    return True


def price_history(yf_t, previous, session):
    # An overlap tests both split-adjusted close and total-return adjustments.
    # Corporate actions, gaps and revisions invalidate the cached prefix.
    if previous and session and len(previous.daily_bars)>1 and _reusable_prices(previous.daily_bars):
        old=previous.daily_bars
        end=old[-1]["trade_date"]
        recent=yf_t.history(start=end,auto_adjust=False)
        if recent is not None and len(recent)>1 and recent.index.is_unique and recent.index.is_monotonic_increasing and recent.index[0].date().isoformat()==end and recent.index[-1].date().isoformat()==session:
            first=recent.iloc[0]
            if ("Adj Close" in recent and abs(first["Close"]-old[-1]["close_price"])<.0001
                and abs(first["Adj Close"]-old[-1]["adj_close"])<.0001
                and not any(recent.get("Stock Splits",[])) and not any(recent.get("Dividends",[]))
                and not recent[["Open","High","Low","Close","Adj Close"]].isna().any().any()):
                fields={"open_price":"Open","high_price":"High","low_price":"Low","close_price":"Close","adj_close":"Adj Close","volume":"Volume"}
                prefix=pd.DataFrame(old[:-1])
                dates=pd.to_datetime(prefix["trade_date"]).dt.tz_localize(recent.index.tz)
                prefix=prefix[list(fields)].rename(columns=fields)
                prefix.index=pd.DatetimeIndex(dates)
                prefix["Stock Splits"]=0.
                prefix["Dividends"]=0.
                return pd.concat([prefix,recent]),True
    return yf_t.history(period="5y",auto_adjust=False),False


class YFinanceProvider(MarketDataProvider):
    name = "yfinance"

    def fetch_ticker(self, ticker: str) -> ProviderFetchResult:
        t = ticker.upper().strip()
        try:
            yf_t = yf.Ticker(t)
            previous = self.previous(t) if getattr(self,"previous",None) else None
            hist,incremental=price_history(yf_t,previous,getattr(self,"session",None))
            if hist is None or hist.empty:
                return ProviderFetchResult(
                    ticker=t,
                    success=False,
                    source=self.name,
                    message=f"No daily price history returned from Yahoo Finance for {t}",
                )

            complete = complete_close(hist, getattr(self, "session", None), lambda **kw: yf_t.history(**kw), t)
            close_repaired = complete is not hist
            opening_extreme = complete.attrs.get("opening_extreme")
            hist = complete
            # Daily history can include the current, unfinished US session.
            now_et = pd.Timestamp.now(tz="America/New_York")
            cutoff = last_close(now_et.to_pydatetime())
            hist = hist.loc[:min(getattr(self, "session", None) or cutoff, cutoff)]
            hist = hist.dropna(subset=["Open", "High", "Low", "Close"])
            if hist.empty:
                return ProviderFetchResult(t, False, self.name, "No completed daily bars")

            disclosed=getattr(self,"disclosed",{}).get(t)
            screen_info = None
            session = getattr(self, "session", None)
            if (
                incremental and not disclosed and session
                and hist.index[-1].date().isoformat() == session
                and getattr(self, "verified_statements", {}).get(t)
                and getattr(self, "filing_dates", {}).get(t, {}).get("checked") == session
                and t not in ("AAPL", "NVDA", "KLAC")
            ):
                screen_info = same_session_info(
                    getattr(self, "screen_quotes", {}).get(t),
                    previous, session, float(hist["Close"].iloc[-1]), now_et.to_pydatetime(),
                )
            info: dict[str, Any] = {}
            try:
                if screen_info:
                    info = screen_info
                elif disclosed:
                    # The screener already supplied the exchange, price and market cap.
                    info=dict(shortName=disclosed.get("company_name"),exchange=disclosed.get("exchange"),
                              currency="USD",sector=disclosed.get("sector"),
                              sharesOutstanding=disclosed["market_cap"]/disclosed["price"])
                else:info = yf_t.info or {}
            except Exception as exc:
                from app.data_services import limited
                if limited(exc):raise
                info = {}

            raw_sector = info.get("sector") or "Unknown"
            gics_sector = _map_sector(raw_sector)
            industry = info.get("industry") or ""
            is_cyclical = 1 if gics_sector in ("Energy", "Materials") else 0
            beta = float(info.get("beta") or 1.0)
            shares_info = float(info.get("sharesOutstanding") or 0.0)
            mcap_info = float(info.get("marketCap") or 0.0)

            sec = {
                "incremental": incremental,
                "close_repaired": close_repaired,
                "opening_extreme": opening_extreme,
                "screen_metadata": bool(screen_info),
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
                when=info.get("earningsTimestampStart") or info.get("earningsTimestamp")
                event_date=pd.Timestamp(when,unit="s",tz="America/New_York").date() if when else None
                cal = {"Earnings Date":event_date} if event_date and event_date>=hist.index[-1].date() else ({} if disclosed else yf_t.calendar)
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

            if info.get("financialCurrency") not in (None, info.get("currency", "USD")):
                return ProviderFetchResult(t, False, self.name, "Statement currency differs from quote currency")
            fin_rows = getattr(self,"verified_statements",{}).get(t,[])
            periods=[]
            if not fin_rows:
                filings = []
                try:
                    index=getattr(self,"filing_dates",{}).get(t,{})
                    checked=index.get("checked")==hist.index[-1].date().isoformat() and index.get("reports")
                    for filing in ([] if checked else yf_t.sec_filings or []):
                        form = filing.get("type")
                        if form not in {"10-K", "10-Q"}:
                            continue
                        exhibit = (filing.get("exhibits") or {}).get(form, "")
                        match = re.search(r"[-_](\d{8})\.htm", exhibit)
                        if match:
                            filings.append((form, pd.Timestamp(match[1]), str(filing["date"])[:10]))
                except (ValueError, TypeError, KeyError, OSError):
                    pass

                periods = [("FY", yf_t.income_stmt, yf_t.balance_sheet, yf_t.cashflow)]
                try:
                    periods.append(("TTM", *_trailing_statements(yf_t)))
                except Exception:
                    pass
            for kind, inc, bal, cf in periods:
                if inc is None or bal is None or cf is None:
                    continue
                for col in list(inc.columns)[:5]:
                    p_end = pd.Timestamp(col).strftime("%Y-%m-%d")
                    # Yahoo rounds some fiscal ends to month-end. Match only the same fiscal week.
                    filed = next((date for form, end, date in filings
                                  if (kind == "TTM" or form == "10-K")
                                  and abs((end - pd.Timestamp(col)).days) <= 7), None)
                    avail = compute_available_date(p_end, filed)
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
                    retained_earnings = _pick(bal, col, ["Retained Earnings"], 0.0)
                    eq = _pick(bal, col, ["Stockholders Equity", "Common Stock Equity"], max(0.0, ta - tl))
                    tbv = _pick(bal, col, ["Tangible Book Value", "Net Tangible Assets"], eq)
                    sh = _pick(inc, col, ["Diluted Average Shares", "Basic Average Shares"], _pick(bal, col, ["Ordinary Shares Number", "Share Issued"], 0.0))

                    if not (rev > 0 and sh > 0 and col in cf.columns and col in bal.columns
                            and pd.notna(cf.get(col).get("Operating Cash Flow"))):
                        continue
                    fin_rows.append({
                        "ticker": t,
                        "period_type": kind,
                        "period_end_date": p_end,
                        "filing_date": filed,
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
                        "retained_earnings": retained_earnings,
                        "preferred_stock": 0.0,
                        "minority_interest": 0.0,
                        "shareholders_equity": eq,
                        "tangible_book_value": tbv,
                        "shares_diluted": sh if sh > 0 else shares_info,
                    })

            if getattr(self,"filing_dates",{}).get(t):
                from app.filing_index import reconcile_dates
                from types import SimpleNamespace
                reconcile_dates(SimpleNamespace(financials_pit=fin_rows), self.filing_dates[t], hist.index[-1].date().isoformat())
            # Build daily bars (up to 1260 bars)
            hist = hist.tail(1260).copy()
            closes = hist["Close"].astype(float).tolist()
            adj_col = "Adj Close" if "Adj Close" in hist.columns else "Close"
            adj_closes = hist[adj_col].astype(float).tolist()
            vols = hist["Volume"].fillna(0).astype(int).tolist()
            statements = sorted((r for r in fin_rows if r["filing_date"]),key=lambda r:r["period_end_date"],reverse=True)
            returns = hist[adj_col].astype(float).pct_change()
            returns.index = returns.index.normalize().tz_localize(None)
            benchmark = _benchmark_returns(now_et.date()).reindex(returns.index)
            beta_history = returns.rolling(252,min_periods=60).cov(benchmark)/benchmark.rolling(252,min_periods=60).var()
            splits = hist.get("Stock Splits",pd.Series(0.,index=hist.index))
            split_days = [d.date().isoformat() for d in splits[splits>0].index]

            previous_caps = {b["trade_date"]:b.get("market_cap") for b in previous.daily_bars} if incremental else {}
            bars: list[dict[str, Any]] = []
            # Compute rolling values once per ticker, not once per lookback per bar.
            volumes=pd.Series(closes)*pd.Series(vols)
            turnover=volumes.rolling(30,min_periods=1).mean().tolist()
            sma=pd.Series(adj_closes).rolling(200,min_periods=1).mean().tolist()
            for idx, (dt_idx, row) in enumerate(hist.iterrows()):
                c = float(row["Close"])
                ac = float(row[adj_col]) if pd.notna(row[adj_col]) else c
                day = dt_idx.date().isoformat()
                available = next((r for r in statements if r["available_date"] <= day),None)
                historical_shares = available["shares_diluted"] if available and not any(d>available["period_end_date"] for d in split_days) else None
                shares = shares_info if idx == len(hist)-1 and shares_info>0 else historical_shares
                mcap = previous_caps.get(day,c*shares if shares else None)
                avg_dv=turnover[idx]
                sma200=sma[idx]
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
                    "market_cap": round(mcap, 2) if mcap is not None else None,
                    "avg_daily_vol_30d_usd": round(avg_dv, 2),
                    "sma_200": round(sma200, 4),
                    "momentum_6m": round(mom6, 4),
                    "momentum_6m_pct_rank": 50.0,
                    "beta_2y": float(beta_history.iloc[idx]) if np.isfinite(beta_history.iloc[idx]) else (beta if idx==len(hist)-1 else None),
                    "days_to_earnings": days_to_earn if idx == len(hist) - 1 else None,
                })

            bid,ask=info.get("bid"),info.get("ask")
            sec["spread_bps"] = round(20000*(ask-bid)/(ask+bid),2) if bid and ask and 0<bid<=ask<1.1*bid else None
            if days_to_earn is not None and days_to_earn>=0 and isinstance(cal,dict):
                forecast=cal.get("Earnings Average",info.get("earningsAverage"))
                if isinstance(forecast,(int,float)) and np.isfinite(forecast):
                    sec["next_consensus"]={"date":ed_date.isoformat(),"mean":forecast,
                                            "source":"YAHOO_CALENDAR"}
            sec["bid_time"]=info.get("bidTime")
            sec["ask_time"]=info.get("askTime")
            sec["eps_forward"]=info.get("forwardEps")
            sec["eps_period"]=info.get("nextFiscalYearEnd")
            sec["split_ratio"]=float(splits.iloc[-1]) if splits.iloc[-1]>0 else None
            sec["dividend"]=float(hist["Dividends"].iloc[-1]) if "Dividends" in hist and hist["Dividends"].iloc[-1]>0 else None
            sec["event"]=None
            earnings=info.get("earningsTimestamp")
            if earnings:
                event_day=pd.Timestamp(earnings,unit="s",tz="America/New_York").date()
                if 0<=(hist.index[-1].date()-event_day).days<=40 and earnings<=now_et.timestamp():
                    try:
                        actual=yf_t.earnings_history.dropna(subset=["epsActual","epsEstimate"]).iloc[-1]
                        if 0<=(event_day-actual.name.date()).days<100 and abs(actual["epsEstimate"])>.001:
                            when_et=pd.Timestamp(earnings,unit="s",tz="America/New_York")
                            minute=when_et.hour*60+when_et.minute
                            phase="PRE" if 240<=minute<570 else "POST" if 960<=minute<1260 else "UNKNOWN"
                            surprise=float((actual["epsActual"]-actual["epsEstimate"])/abs(actual["epsEstimate"]))
                            if np.isfinite(surprise):
                                sec["event"]=[event_day.isoformat(),surprise]
                                sec["event_info"]=dict(date=event_day.isoformat(),stamp=when_et.isoformat(),phase=phase,
                                    actual=float(actual["epsActual"]),consensus=float(actual["epsEstimate"]),
                                    source="YAHOO_HISTORY",surprise=surprise,quarter=actual.name.date().isoformat())
                    except (ValueError,TypeError,KeyError,AttributeError,IndexError,OSError):
                        pass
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
