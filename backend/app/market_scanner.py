from __future__ import annotations

import json
import logging
import os
from pathlib import Path
import sqlite3
import time
import urllib.request
from collections import Counter
from zoneinfo import ZoneInfo
from app.data_services import Services, collect_batches, limited as is_limited
from app.public_sources import AGENT
from datetime import date, datetime, timedelta, timezone
from typing import Any

import numpy as np
import pandas as pd
import yfinance as yf

from app.providers.external_api_provider import FMPProvider
from app.market_policy import fair_queue, history_dir, coverage, waiting_counts, reference_for_day, MIN_COVERAGE
from app.filing_index import reconcile_dates, refresh_index, supplement_filing
from app.market_input_cache import MarketInputCache, current_statement, verified_replacement
from app.scan_clock import last_close
from app.screen_metadata import closing_extreme, regular_session, snapshot as quote_snapshot
from app.disclosures import eligible, load_pack, replace_statements, evidence as disclosure_evidence, fund_score
from app.listing_directory import listed_equities, listing_aliases
from app.providers.yfinance_provider import YFinanceProvider
from app.resonance_engine import classify_resonance, run_scoring_pipeline



_SEC_CACHE: dict[str, Any] = {"ts": 0.0, "data": None}
_REGIME_CACHE: dict[str, Any] = {"ts": 0.0, "data": None}


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _compute_next_scan_iso(now: datetime, frequency_mode: str) -> str:
    if frequency_mode == "TWICE_DAILY":
        nxt = now + timedelta(hours=12)
    elif frequency_mode == "EVERY_6H":
        nxt = now + timedelta(hours=6)
    else:
        nxt = now + timedelta(hours=24)
    return nxt.strftime("%Y-%m-%dT%H:%M:%SZ")


def fetch_sec_exchange_universe(live_network: bool = True) -> dict[str, Any]:
    """Fetch official SEC EDGAR all-US-exchange ticker registry (cached 12h)."""
    fallback = {
        "source": "SEC_EDGAR_CACHED_BASELINE",
        "all_filers": 10338,
        "total_listed": 7625,
        "exchanges": {"Nasdaq": 4336, "NYSE": 3245, "CBOE": 44, "OTC": 2550, "OTHER": 163},
    }
    if not live_network:
        return fallback

    now_ts = time.time()
    if _SEC_CACHE["data"] is not None and (now_ts - float(_SEC_CACHE["ts"])) < 43200.0:
        return dict(_SEC_CACHE["data"])

    try:
        req = urllib.request.Request(
            "https://www.sec.gov/files/company_tickers_exchange.json",
            headers={"User-Agent": AGENT, "Accept": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=8) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        rows = payload.get("data") or []
        exchanges: dict[str, int] = {}
        for item in rows:
            ex = item[3] if len(item) > 3 and item[3] else "OTHER"
            exchanges[ex] = exchanges.get(ex, 0) + 1
        major = int(exchanges.get("Nasdaq", 0) + exchanges.get("NYSE", 0) + exchanges.get("CBOE", 0))
        res = {
            "source": "SEC_EDGAR_LIVE",
            "ciks": {r[2]:r[0] for r in rows},
            "all_filers": len(rows),
            "total_listed": major if major > 0 else len(rows),
            "exchanges": exchanges,
        }
        _SEC_CACHE["ts"] = now_ts
        _SEC_CACHE["data"] = res
        return res
    except Exception:
        return fallback


def _extract_ticker_df(panel: pd.DataFrame, ticker: str) -> pd.DataFrame:
    if panel is None or panel.empty:
        return pd.DataFrame()
    if isinstance(panel.columns, pd.MultiIndex):
        lvl0 = panel.columns.get_level_values(0)
        if ticker in lvl0:
            sub = panel[ticker].copy()
            return sub.dropna(subset=["Close"]) if "Close" in sub.columns else sub
        lvl1 = panel.columns.get_level_values(1)
        if ticker in lvl1:
            sub = panel.xs(ticker, axis=1, level=1).copy()
            return sub.dropna(subset=["Close"]) if "Close" in sub.columns else sub
        return pd.DataFrame()
    return panel.dropna(subset=["Close"]).copy() if "Close" in panel.columns else pd.DataFrame()


def evaluate_market_regime(
    conn: sqlite3.Connection,
    live_network: bool = True,
    override: str | None = None,
    as_of: str | None = None,
    *, market_bars: dict | None = None,
) -> dict[str, Any]:
    """
    Evaluate Layer 1 Macro Market Regime using live SPY/QQQ/IWM/^VIX (with SQLite breadth fallback).
    """
    data: dict[str, Any] | None = None

    from app.regime_model import regime_signal, report, etf_factors
    cutoff = last_close(_now_utc())
    cutoff = min(as_of or cutoff, cutoff)
    if live_network:
        now_ts = time.time()
        if _REGIME_CACHE["data"] is not None and _REGIME_CACHE.get("cutoff")==cutoff and (now_ts - float(_REGIME_CACHE["ts"])) < 600.0:
            data = dict(_REGIME_CACHE["data"])
        else:
            try:
                dl = yf.download(["SPY", "QQQ", "IWM", "IEF", "^VIX", "^SOX", "^IRX", "^GSPC"], period="2y", auto_adjust=False, group_by="ticker", progress=False, threads=False)
                dl = dl.loc[:cutoff]
                from app.daily_close import complete_panel
                dl, repaired = complete_panel(dl, cutoff, yf.Ticker)
                spy_df = _extract_ticker_df(dl, "SPY")
                qqq_df = _extract_ticker_df(dl, "QQQ")
                vix_df = _extract_ticker_df(dl, "^VIX")
                iwm_df = _extract_ticker_df(dl, "IWM")
                if not spy_df.empty and len(spy_df) >= 50:
                    spy_close = float(spy_df["Close"].iloc[-1])
                    spy_sma50 = float(spy_df["Close"].rolling(50).mean().iloc[-1])
                    spy_sma200 = float(spy_df["Close"].rolling(min(200, len(spy_df))).mean().iloc[-1])
                    spy_ret = spy_df["Close"].pct_change()
                    vol_up = spy_df["Volume"] > spy_df["Volume"].shift(1)
                    dist_days_20d = int(((spy_ret <= -0.002) & vol_up).iloc[-20:].sum())
                    qqq_close = float(qqq_df["Close"].iloc[-1]) if not qqq_df.empty else round(spy_close * 0.88, 2)
                    qqq_sma50 = float(qqq_df["Close"].rolling(min(50, len(qqq_df))).mean().iloc[-1]) if not qqq_df.empty else qqq_close
                    iwm_close = float(iwm_df["Close"].iloc[-1]) if not iwm_df.empty else round(spy_close * 0.39, 2)
                    vix_close = float(vix_df["Close"].iloc[-1]) if not vix_df.empty else 16.2
                    from app.benchmarks import total_return_pair
                    from app.trader_lab import price_map
                    spy_prices = price_map(spy_df, "Adj Close")
                    sox_prices = price_map(_extract_ticker_df(dl, "^SOX"), "Close")
                    signal = regime_signal(spy_prices, price_map(_extract_ticker_df(dl,"IEF"), "Adj Close"), spy_df.index[-1].date().isoformat(), report()["selected"])
                    data = {
                        "etf_factors":etf_factors([spy_df,qqq_df,_extract_ticker_df(dl,"IEF")],spy_df.index[-1].date().isoformat()),
                        "signal":signal,
                        "spy_total":total_return_pair(spy_df),
                        "spy_prices":spy_prices, "sox_prices":sox_prices,
                        "p10_index": price_map(_extract_ticker_df(dl, "^GSPC"), "Close") if isinstance(dl.columns, pd.MultiIndex) else {},
                        "bill_rates":{i.date().isoformat():float(v) for i,v in _extract_ticker_df(dl,"^IRX").get("Close",{}).items() if np.isfinite(v) and -5<=v<30},
                        "macro_day":spy_df.index[-1].date().isoformat(),
                        "close_repairs":repaired,
                        "regime_verified":bool(signal and (not as_of or signal["day"]==as_of)),
                        "source": "YAHOO_FINANCE_LIVE",
                        "spy_close": round(spy_close, 2),
                        "spy_sma50": round(spy_sma50, 2),
                        "spy_sma200": round(spy_sma200, 2),
                        "qqq_close": round(qqq_close, 2),
                        "qqq_sma50": round(qqq_sma50, 2),
                        "iwm_close": round(iwm_close, 2),
                        "vix_close": round(vix_close, 2),
                        "dist_days_20d": dist_days_20d,
                    }
                    # Preserve actual ETF candles from this request only. Never
                    # infer candles from the proxy values used on a degraded feed.
                    if isinstance(dl.columns, pd.MultiIndex):
                        from app.wyckoff_watch import capture
                        data["_wyckoff_market"] = {
                            k: capture(frame) for k, frame in
                            (("SPY", spy_df), ("QQQ", qqq_df), ("IWM", iwm_df))
                        }
                    _REGIME_CACHE["cutoff"] = cutoff
                    _REGIME_CACHE["ts"] = now_ts
                    _REGIME_CACHE["data"] = dict(data)
            except Exception as exc:
                logging.warning("Regime inputs unavailable: %s",type(exc).__name__)
                data = None

    if not live_network and conn is not None:
        latest = conn.execute("SELECT regime_snapshot_json FROM market_scan_runs ORDER BY scan_id DESC LIMIT 1").fetchone()
        if latest:
            stored = json.loads(latest[0])
            if stored.get("source") == "YAHOO_FINANCE_LIVE" and stored.get("signal"):
                stored.pop("full_market_audit",None)
                data = stored

    if data is None:
        # Deterministic breadth/regime snapshot derived from active SQLite securities
        latest_dt_row = conn.execute("SELECT MAX(as_of_date) AS d FROM mm_signals").fetchone()
        latest_dt = str(latest_dt_row["d"]) if latest_dt_row and latest_dt_row["d"] else None
        above_200_pct = 62.0
        if latest_dt:
            rows = conn.execute(
                """
                SELECT d.close_price, d.sma_200
                FROM daily_market_data d
                WHERE d.trade_date = ? AND d.sma_200 > 0
                """,
                (latest_dt,),
            ).fetchall()
            if rows:
                above_200_pct = round(sum(1 for r in rows if r["close_price"] > r["sma_200"]) / len(rows) * 100.0, 1)
        data = {
            "source": "SQLITE_BREADTH_PROXY",
            "spy_close": 598.40,
            "spy_sma50": 584.20,
            "spy_sma200": 552.80,
            "qqq_close": 514.60,
            "qqq_sma50": 502.10,
            "iwm_close": 236.50,
            "vix_close": 15.8 if above_200_pct >= 50.0 else 24.5,
            "dist_days_20d": 2 if above_200_pct >= 50.0 else 5,
            "breadth_above_200sma_pct": above_200_pct,
        }

    captured = data.pop("_wyckoff_market", {})
    if market_bars is not None and live_network:
        market_bars.update(captured)
    signal = data.get("signal")
    verified = bool(signal and data.get("regime_verified") and (not as_of or signal["day"] == as_of))
    automatic = "BULL_CONFIRMED" if verified and signal["side"]=="BULL" else "BEAR_DEFENSIVE"
    if override in ("VOLATILE_CAUTION", "BEAR_LOCKDOWN"):
        override="BEAR_DEFENSIVE"
    forced = override in ("BULL_CONFIRMED", "BEAR_DEFENSIVE")
    effective = override if forced else automatic
    bull = effective=="BULL_CONFIRMED"
    allowed = verified or (not live_network and forced)
    return {
        **data,
        "regime_verified": verified,
        "natural_regime": automatic,
        "regime": effective,
        "market_side": "BULL" if bull else "BEAR",
        "override_active": forced,
        "max_gross_exposure_pct": 100.0 if bull else 25.0,
        "risk_multiplier": 1.0 if bull else .5,
        "new_entries_allowed": allowed,
        "label_zh": ("牛市進取 · 股票上限 100%" if bull else "熊市防守 · 股票上限 25%") if allowed else "等候完整收市資料",
    }


def _upsert_provider_result(conn: sqlite3.Connection, res: Any) -> None:
    s = res.security
    conn.execute(
        """
        INSERT INTO securities
        (ticker, company_name, exchange, currency, gics_sector, gics_industry, is_cyclical, is_active, delisted_date)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(ticker) DO UPDATE SET company_name=excluded.company_name,
        gics_sector=excluded.gics_sector, gics_industry=excluded.gics_industry,
        exchange=excluded.exchange, currency=excluded.currency, is_cyclical=excluded.is_cyclical
        """,
        (
            s["ticker"],
            s["company_name"],
            s["exchange"],
            s["currency"],
            s["gics_sector"],
            s["gics_industry"],
            s["is_cyclical"],
            s["is_active"],
            s["delisted_date"],
        ),
    )
    for fr in res.financials_pit:
        cols = list(fr.keys())
        placeholders = ",".join("?" for _ in cols)
        conn.execute(
            f"INSERT OR REPLACE INTO financial_statements_pit ({','.join(cols)}) VALUES ({placeholders})",
            [fr[c] for c in cols],
        )
    for b in res.daily_bars:
        conn.execute(
            """
            INSERT OR REPLACE INTO daily_market_data
            (ticker, trade_date, open_price, high_price, low_price, close_price, adj_close,
             volume, market_cap, avg_daily_vol_30d_usd, sma_200, momentum_6m, momentum_6m_pct_rank, beta_2y, days_to_earnings)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                b["ticker"],
                b["trade_date"],
                b["open_price"],
                b["high_price"],
                b["low_price"],
                b["close_price"],
                b["adj_close"],
                b["volume"],
                b["market_cap"],
                b["avg_daily_vol_30d_usd"],
                b["sma_200"],
                b["momentum_6m"],
                b["momentum_6m_pct_rank"],
                b["beta_2y"],
                b["days_to_earnings"],
            ),
        )


def _transient_screener_error(error: Exception) -> bool:
    """Retry a timed-out page or a temporary gateway error, never a quota response."""
    response = getattr(error, "response", None)
    status = getattr(response, "status_code", None) or getattr(error, "code", None)
    if status == 429 or is_limited(error) or is_limited(type(error).__name__):
        return False
    headers = getattr(response, "headers", None) or {}
    if any(str(k).lower() == "retry-after" for k in headers):
        return False
    if isinstance(status, int) and status >= 400:
        return status in (408, 500, 502, 503, 504)
    return isinstance(error, TimeoutError) or "timeout" in type(error).__name__.lower()


def scan_all_us_exchange_equities(live_network: bool = True) -> dict[str, Any]:
    """
    PASS 1 — GENUINE 100% FULL-MARKET US EQUITY SWEEP.
    Paginates Yahoo Finance's official US Exchange Screener across ALL stocks on
    Nasdaq (NMS/NGM/NCM), NYSE (NYQ), and AMEX (ASE) (~7,350+ equities), computing
    zero-sampling full-market breadth and dynamically discovering Stage 2 + Value winners.
    """
    if not live_network:
        return {
            "mode": "OFFLINE_CACHE",
            "pages_fetched": 0,
            "duration_sec": 0.0,
            "total_exchange_equities": 7351,
            "tickers_actually_evaluated": 0,
            "coverage_pct": 0.0,
            "exchanges_covered": ["NMS", "NYQ", "NGM", "NCM", "ASE"],
            "breadth": {
                "advancing": 1226,
                "declining": 5431,
                "ad_ratio": 0.23,
                "pct_above_50sma": 28.7,
                "pct_above_200sma": 28.4,
                "new_highs_52w": 741,
                "new_lows_52w": 1686,
            },
            "full_market_funnel": {
                "total_evaluated": 7351,
                "liquid_pool": 3526,
                "stage2_pre_pass": 576,
                "value_pre_pass": 1141,
                "dual_pre_pass": 148,
            },
            "first_5_symbols": [],
            "last_5_symbols": [],
            "discovered_candidates": [],
            "top_stage2_discoveries": [],
            "top_value_discoveries": [],
        }

    t0 = time.time()
    query = yf.EquityQuery("and", [
        yf.EquityQuery("eq", ["region", "us"]),
        yf.EquityQuery("is-in", ["exchange", "NMS", "NYQ", "NGM", "NCM", "ASE", "PCX", "BTS"]),
    ])

    roster = listed_equities()
    quotes = {}
    offset = 0
    pages = 0
    total_reported = 0
    page_retries = 0
    recovery=None
    while True:
        try:
            res = yf.screen(query, size=250, offset=offset, sortField="intradaymarketcap", sortAsc=False)
        except Exception as error:
            # Two extra calls across the entire sweep. Advance neither the
            # offset nor the page count until this exact page has arrived.
            if page_retries < 2 and _transient_screener_error(error):
                page_retries += 1
                logging.warning("Screener offset %d: %s, retry %d/2",
                                offset, type(error).__name__, page_retries)
                time.sleep(2 ** (page_retries - 1))
                continue
            from app.session_quotes import recover_quotes
            restored=recover_quotes(roster,_now_utc())
            if not restored:raise
            quotes,recovery=restored
            recovery["error"]=type(error).__name__
            logging.warning("Screener unavailable. Refiltering %d records from %s",len(quotes),recovery["archive"])
            break
        if pages == 0:
            total_reported = int(res.get("total") or 0)
        batch = res.get("quotes") or []
        if not batch or not total_reported:
            raise RuntimeError(f"Incomplete market pagination at offset {offset} of {total_reported}")
        before = len(quotes)
        for item in batch:
            if item.get("symbol"):
                quotes[item["symbol"].upper()] = item
        if before == len(quotes) and offset + len(batch) < total_reported:
            raise RuntimeError("Screener pagination stalled")
        pages += 1
        offset += len(batch)
        if offset >= total_reported:
            break

    # Reconcile paging races, missing listings and share classes against a fresh directory.
    et=ZoneInfo("America/New_York")
    def session_date(q):
        timestamp=q.get("regularMarketTime")
        return datetime.fromtimestamp(timestamp,et).date() if isinstance(timestamp,(float,int)) else None
    days=Counter(d for q in quotes.values() if (d:=session_date(q)))
    current_day=days.most_common(1)[0][0] if days else None
    from app.session_quotes import restore_fields, screen_gaps, LIQUID, TECH, VALUE
    restored = {} if recovery else restore_fields(roster,quotes,current_day.isoformat() if current_day else None,history_dir())
    repair = dict(calls=0, retries=0, page_retries=page_retries, limited=0, failures=0, restored=len(restored), refreshed=0)
    from app.session_quotes import repair_order, chart_fields
    attempted = set()
    missing = repair_order((roster.keys() - quotes.keys()) | {
        t for t,q in quotes.items() if not q.get("regularMarketPrice") or not session_date(q)
        or session_date(q)!=current_day or screen_gaps(q)[1]}, history_dir())
    if missing and not recovery:
        from yfinance.data import YfData
        client = YfData()
        for start in range(0, len(missing), 80):
            symbols = missing[start:start + 80]
            attempted.update(symbols)
            for attempt in range(2):
                repair["calls"] += 1
                try:
                    response = client.get_raw_json("https://query1.finance.yahoo.com/v7/finance/quote",
                                                   params={"symbols": ",".join(symbols)}, timeout=20)
                    for item in response["quoteResponse"]["result"]:
                        t = item.get("symbol")
                        if (t not in symbols or not current_day or session_date(item)!=current_day
                                or (item.get("regularMarketPrice") or 0)<=0):
                            continue
                        old=quotes.get(t,{})
                        if session_date(old)!=current_day or not old.get("regularMarketPrice"):
                            quotes[t]=item
                            repair["refreshed"]+=1
                        elif all(old.get(k)==item.get(k) for k in ("regularMarketTime","regularMarketPrice","currency")):
                            patch={k:item[k] for k in LIQUID+TECH+VALUE if old.get(k) is None and item.get(k) is not None}
                            old.update(patch)
                            repair["refreshed"]+=int(bool(patch))
                    break
                except Exception as exc:
                    status=getattr(getattr(exc,'response',None),'status_code',None)
                    if is_limited(exc) or status==429:
                        repair["limited"]+=1
                        break
                    if attempt==0 and (status in (500,502,503,504) or "timeout" in type(exc).__name__.lower()):
                        repair["retries"]+=1
                        time.sleep(1)
                        continue
                    repair["failures"]+=1
                    logging.warning("Directory quote lookup failed: %s",type(exc).__name__)
                    break
            if repair["limited"]:
                break
    # Bounded second route for previously unresolved inputs. Never bypass a provider limit.
    if current_day and history_dir() and missing and not recovery and not repair["limited"]:
        from urllib.parse import quote
        root = history_dir()
        try:
            prev = json.loads((root/"screen-retry.json").read_text())
        except (OSError, ValueError):
            prev = {}
        viable = [t for t in missing if t in prev and session_date(quotes.get(t, {})) == current_day
                  and (quotes[t].get("regularMarketPrice") or 0)>0
                  and set(screen_gaps(quotes[t])[1]) & (set(TECH) | {"averageDailyVolume3Month"})]
        # A price/volume chart cannot provide market cap. Keep every such
        # listing in the full quote retry queue without consuming chart slots.
        repair["chart_deferred_market_cap"] = sum(quotes[t].get("marketCap") is None for t in viable)
        viable = [t for t in viable if quotes[t].get("marketCap") is not None]
        repair["chart_calls"] = repair["chart_restored"] = 0
        for t in sorted(viable, key=lambda x: (prev[x].get("last_chart") or "", x))[:24]:
            repair["chart_calls"] += 1
            quotes[t]["chart_attempted"] = True
            try:
                data = client.get_raw_json("https://query1.finance.yahoo.com/v8/finance/chart/"+quote(t,safe=""),
                                           params={"interval":"1d","range":"2y"},timeout=8)
                patch = chart_fields(data,t,current_day.isoformat(),quotes[t])
                if patch:
                    quotes[t].update(patch)
                    restored.setdefault(t,{}).update({k:"YAHOO_CHART_DAILY" for k in patch})
                    repair["chart_restored"] += 1
            except Exception as exc:
                if is_limited(exc) or getattr(getattr(exc,"response",None),"status_code",None)==429:
                    repair["limited"] += 1
                    break
                repair["failures"] += 1
                if repair["failures"] >= 4:
                    break
    elapsed = round(time.time() - t0, 2)
    reference_day = recovery["day"] if recovery else current_day.isoformat() if current_day else None
    panel = _screen_panel(roster,quotes,reference_day,repair,elapsed,pages,total_reported,recovery,attempted,restored)
    if history_dir() and not recovery:
        return _separate_intraday(panel,roster,_now_utc())
    return panel


def _separate_intraday(panel, roster, now):
    """Keep the live pass for every symbol. PIT scoring requires a completed bar."""
    from app.session_quotes import ET, recover_quotes, UNDECIDED
    local = now.astimezone(ET)
    if not (regular_session(now) and
            panel["quote_reference_session"] == local.date().isoformat()):
        return panel
    saved = recover_quotes(roster,now,for_closing_model=True)
    if not saved:
        raise RuntimeError("No matching completed panel for intraday research. Keep previous publication.")
    quotes, source = saved
    # New symbols still get an explicit decision, even without a prior close.
    for ticker in panel["decisions"]:
        if ticker not in quotes:
            quotes[ticker] = {"symbol":ticker}
    close = _screen_panel(roster,quotes,source["day"],panel["quote_repair"],panel["duration_sec"],
                          panel["pages_fetched"],panel["provider_reported"],None)
    close["close_source"] = source
    counts = Counter(r["status"] for r in panel["decisions"].values())
    close["intraday"] = dict(day=panel["quote_reference_session"],captured=local.isoformat(timespec="seconds"),
                              total=len(panel["decisions"]),counts=dict(counts),
                              decided=sum(n for k,n in counts.items() if k not in UNDECIDED))
    for ticker, r in panel["decisions"].items():
        snapshot = dict(status=r["status"], missing_fields=r["missing_fields"])
        if r.get("quote_time") and r.get("price") and r.get("currency") == "USD":
            stamp = datetime.fromtimestamp(r["quote_time"],ET)
            if stamp.date() == local.date() and stamp <= local and stamp.hour*60 + stamp.minute >= 570:
                snapshot.update(price=r["price"],quote_time=r["quote_time"],time_et=stamp.strftime("%H:%M:%S"))
        close["decisions"][ticker].update(intraday=snapshot, repair_attempted=r["repair_attempted"],
                                           chart_attempted=r["chart_attempted"])
    return close


def _screen_panel(roster,quotes,reference_day,repair,elapsed,pages,total_reported,recovery,attempted=(),restored=None):
    restored = restored or {}
    from app.session_quotes import screen_gaps
    all_quotes = list(quotes.values())
    exchange_tz = ZoneInfo("America/New_York")
    quote_days = {q["symbol"]: datetime.fromtimestamp(q["regularMarketTime"],exchange_tz).date().isoformat()
                  for q in all_quotes if isinstance(q.get("regularMarketTime"),(float,int)) and q.get("symbol")}
    observed_days = Counter(quote_days.values())
    if not observed_days:
        raise RuntimeError("Market data provider returned no dated quotes")
    valid = [q for q in all_quotes if (q.get("regularMarketPrice") or 0)>0 and quote_days.get(q.get("symbol"),"")==reference_day]
    adv = sum(1 for x in valid if (x.get("regularMarketChangePercent") or 0) > 0)
    dec = sum(1 for x in valid if (x.get("regularMarketChangePercent") or 0) < 0)
    has50 = sum(1 for x in valid if (x.get("fiftyDayAverage") or 0) > 0)
    gt50 = sum(1 for x in valid if (x.get("fiftyDayAverage") or 0) > 0 and x["regularMarketPrice"] > x["fiftyDayAverage"])
    has200 = sum(1 for x in valid if (x.get("twoHundredDayAverage") or 0) > 0)
    gt200 = sum(1 for x in valid if (x.get("twoHundredDayAverage") or 0) > 0 and x["regularMarketPrice"] > x["twoHundredDayAverage"])
    nh52 = sum(1 for x in valid if (x.get("fiftyTwoWeekHigh") or 0) > 0 and x["regularMarketPrice"] >= 0.97 * x["fiftyTwoWeekHigh"])
    nl52 = sum(1 for x in valid if (x.get("fiftyTwoWeekLow") or 0) > 0 and x["regularMarketPrice"] <= 1.03 * x["fiftyTwoWeekLow"])

    liquid = [
        x for x in valid
        if (x.get("marketCap") or 0) >= 200_000_000
        and ((x.get("regularMarketPrice") or 0) * (x.get("averageDailyVolume3Month") or 0)) >= 1_000_000
    ]
    stage2_pre = [
        x for x in liquid
        if (x.get("fiftyDayAverage") or 0) > (x.get("twoHundredDayAverage") or 0) > 0
        and x["regularMarketPrice"] > x["fiftyDayAverage"]
        and (x.get("fiftyTwoWeekLow") or 0) > 0 and x["regularMarketPrice"] >= 1.25 * x["fiftyTwoWeekLow"]
        and (x.get("fiftyTwoWeekHigh") or 0) > 0 and x["regularMarketPrice"] >= 0.75 * x["fiftyTwoWeekHigh"]
    ]
    value_pre = [
        x for x in liquid
        if 0 < (x.get("trailingPE") or 0) <= 16.0
        and (x.get("epsTrailingTwelveMonths") or 0) > 0
    ]
    dual_pre = [
        x for x in stage2_pre
        if 0 < (x.get("trailingPE") or 0) <= 22.0
        and (x.get("epsTrailingTwelveMonths") or 0) > 0
    ]

    dual_top = sorted(dual_pre, key=lambda x: x.get("marketCap") or 0, reverse=True)
    st2_top = sorted(stage2_pre, key=lambda x: x.get("fiftyTwoWeekChangePercent") or 0, reverse=True)
    val_top = sorted(value_pre, key=lambda x: x.get("trailingPE") or 99)
    discovered_candidates: list[dict[str, Any]] = []
    seen_disc: set[str] = set()
    for bucket, tag in ((dual_top, "DUAL_DISCOVERY"), (st2_top, "STAGE2_DISCOVERY"), (val_top, "VALUE_DISCOVERY")):
        for item in bucket:
            sym = str(item["symbol"]).upper()
            if sym in seen_disc:
                continue
            seen_disc.add(sym)
            discovered_candidates.append({
                "ticker": sym,
                "company_name": item.get("shortName") or item.get("longName") or sym,
                "exchange": item.get("exchange") or "US",
                "price": round(float(item.get("regularMarketPrice") or 0), 2),
                "market_cap": round(float(item.get("marketCap") or 0), 0),
                "pe": round(float(item.get("trailingPE") or 0), 2) if item.get("trailingPE") else None,
                "chg_52w_pct": float(item["fiftyTwoWeekChangePercent"]) if item.get("fiftyTwoWeekChangePercent") is not None else None,
                "tag": tag,
                "sector": item.get("sector") or item.get("sectorKey"),
                "_metadata": quote_snapshot(item) if not recovery else {},
            })

    decisions = {}
    for ticker in sorted(roster.keys() | quotes.keys()):
        q = quotes.get(ticker, {})
        fields=[]
        if ticker in seen_disc:
            status = "QUALIFIED"
        elif not q.get("regularMarketPrice") or q.get("regularMarketPrice") <= 0:
            status = "MISSING_QUOTE"
        elif quote_days.get(ticker,"") != reference_day:
            status = "STALE_QUOTE"
        else:
            status,fields = screen_gaps(q)
        decisions[ticker] = {"status": status, "in_directory": ticker in roster,
                             "repair_attempted":ticker in attempted, "chart_attempted":bool(q.get("chart_attempted")),
                             "missing_fields":fields, "restored_fields":restored.get(ticker,{}),
                             "listing": roster.get(ticker),
                             "price": q.get("regularMarketPrice"), "quote_time": q.get("regularMarketTime"),
                             "change_pct": q.get("regularMarketChangePercent"),"year_pct":q.get("fiftyTwoWeekChangePercent"),
                             "market_cap": q.get("marketCap"), "volume_3m": q.get("averageDailyVolume3Month"),
                             "sma50": q.get("fiftyDayAverage"), "sma200": q.get("twoHundredDayAverage"),
                             "low52": q.get("fiftyTwoWeekLow"), "high52": q.get("fiftyTwoWeekHigh"),
                             "pe": q.get("trailingPE"), "eps": q.get("epsTrailingTwelveMonths"),
                             "open": q.get("regularMarketOpen"), "low": q.get("regularMarketDayLow"),
                             "high": q.get("regularMarketDayHigh") if q.get("symbol")==ticker else None,
                             "currency": q.get("currency"), "prev_close": q.get("regularMarketPreviousClose")}
    return {
        "mode": "FULL_MARKET_DIRECTORY_RECONCILED",
        "quote_recovery":recovery, "quote_repair":repair,
        "decisions": decisions,
        "pages_fetched": pages,
        "duration_sec": elapsed,
        "directory_count": len(roster),
        "listing_aliases": listing_aliases(roster, decisions),
        "quote_reference_session": reference_day,
        "provider_reported": total_reported,
        "total_exchange_equities": len(decisions),
        "tickers_actually_evaluated": len(valid),
        "coverage_pct": round(100 * len(valid) / max(1, len(decisions)), 2),
        "exchanges_covered": sorted({r.get("venue","UNKNOWN") for r in roster.values()}),
        "breadth": {
            "advancing": adv,
            "declining": dec,
            "ad_ratio": round(adv / max(1, dec), 2),
            "pct_above_50sma": round((gt50 / max(1, has50)) * 100.0, 1),
            "pct_above_200sma": round((gt200 / max(1, has200)) * 100.0, 1),
            "new_highs_52w": nh52,
            "new_lows_52w": nl52,
        },
        "full_market_funnel": {
            "total_evaluated": len(valid),
            "liquid_pool": len(liquid),
            "stage2_pre_pass": len(stage2_pre),
            "value_pre_pass": len(value_pre),
            "dual_pre_pass": len(dual_pre),
        },
        "first_5_symbols": [str(x.get("symbol")) for x in all_quotes[:5]],
        "last_5_symbols": [str(x.get("symbol")) for x in all_quotes[-5:]],
        "discovered_candidates": discovered_candidates,
        "top_stage2_discoveries": [
            {"ticker": x["symbol"], "name": x.get("shortName") or x["symbol"], "chg_52w_pct": round(float(x.get("fiftyTwoWeekChangePercent") or 0), 1), "price": round(float(x.get("regularMarketPrice") or 0), 2)}
            for x in st2_top[:8]
        ],
        "top_value_discoveries": [
            {"ticker": x["symbol"], "name": x.get("shortName") or x["symbol"], "pe": round(float(x.get("trailingPE") or 0), 1), "price": round(float(x.get("regularMarketPrice") or 0), 2)}
            for x in val_top[:8]
        ],
    }


def _ingest_live_market_batch(
    conn: sqlite3.Connection,
    batch_limit: int,
    extra_discovered: list[dict[str, Any]] | None = None,
    session=None, ciks=None, disclosures=None, screen_rows=None,
) -> dict[str, Any]:
    """Pass 2: Download up to 5y OHLCV + PIT financials for dynamic full-market discoveries + core leaders."""
    core = ["KLAC", "AAPL", "NVDA"]
    waiting = waiting_counts()
    if history_dir():
        sector_file=history_dir()/"sector-map.json"
        sectors=json.loads(sector_file.read_text()) if sector_file.exists() else {}
        if not sectors:
            import gzip
            for file in sorted((history_dir()/"scans").glob("*.json.gz"),reverse=True)[:10]:
                with gzip.open(file,"rt") as f:
                    for ticker,score in json.load(f)["scores"].items():
                        if score.get("sector") and score["sector"]!="Unknown":
                            sectors.setdefault(ticker,score["sector"])
        for row in extra_discovered or []:
            row["sector"]=row.get("sector") or sectors.get(row["ticker"])
    discovered = [r["ticker"] for r in extra_discovered or []]
    held = [r[0] for r in conn.execute("SELECT DISTINCT ticker FROM portfolio_positions WHERE is_open=1")] if conn is not None else []
    tickers = list(dict.fromkeys(core + held + discovered))
    secondary = FMPProvider() if os.getenv("FMP_API_KEY") else None
    sources,latest_periods={},{}
    official,quote_holds,provider_prices={},{},{}
    provider_closes = {}
    close_range_repairs = {}
    filings={}
    annual_repairs,restored={},{}
    accepted={}
    provider = YFinanceProvider()
    provider.screen_quotes = {
        row["ticker"]: row.pop("_metadata", {}) for row in extra_discovered or []
    }
    observed_at = _now_utc()
    cache = MarketInputCache(os.environ.get("SCAN_INPUT_CACHE"),observed_at,session)
    provider.previous=cache.previous
    provider.session=session
    services=Services(history_dir(),observed_at)
    supplements={}
    disclosures=disclosures or {}
    directory={r["ticker"]:r for r in extra_discovered or []}
    comparisons={}
    reused = {}
    dates = {}
    count = 0
    failures = {}
    def usable(result):
        return bool(result.success and result.financials_pit and result.daily_bars)

    def yahoo(ticker):
        services.reserve("Yahoo")
        result=provider.fetch_ticker(ticker)
        hit=is_limited(getattr(result,"message",""))
        services.record("Yahoo",usable(result),hit)
        return result,hit

    def backup(ticker):
        if not secondary or not session or not services.reserve("FMP",5):return None
        result=secondary.fetch_ticker(ticker)
        ok=usable(result) and result.daily_bars[-1]["trade_date"]==session
        services.record("FMP",ok,is_limited(result.message))
        return result if ok else None

    def fetch(ticker):
        result,hit=yahoo(ticker)
        if not result.success and not hit:
            time.sleep(1)
            result,hit=yahoo(ticker)
        if not usable(result):
            result=backup(ticker) or result
        return result,hit

    def accept(res):
        nonlocal count
        if not usable(res):
            if is_limited(res.message):
                failures[res.ticker]="RATE_LIMITED_RETRY"
            else:
                failures[res.ticker]="MISSING_FINANCIALS" if res.success else "PROVIDER_FAILED"
            return
        accepted[res.ticker]=res
        dates[res.ticker]=res.daily_bars[-1]["trade_date"]
        failures.pop(res.ticker,None)
        count+=len(res.daily_bars)
        if len(accepted)%max(1,batch_limit)==0:
            logging.info("Deep scan %d/%d",len(accepted),len(tickers))

    def collect(symbols,workers):
        deferred=collect_batches(symbols,workers,fetch,accept,services)
        for ticker in deferred:
            other=backup(ticker)
            if other:accept(other)
            else:failures[ticker]="RATE_LIMITED_RETRY"

    for t in tickers:
        cached=cache.load(t,session)
        if cached:
            result,stamp=cached
            accepted[t]=result
            dates[t]=session
            reused[t]=stamp
            count+=len(result.daily_bars)
    priority=fair_queue(extra_discovered or [],waiting,reused,waiting)
    uncached=list(dict.fromkeys([t for t in core+held if t not in reused]+list(priority)))
    request_order={t:i for i,t in enumerate(uncached,1)}
    if session:
        from app.market_policy import reusable_statements
        # Check reviewed disclosures before spending the issuer budget on
        # tickers that can already use the provider's filing dates.
        priority = sorted(tickers, key=lambda t: (
            0 if t in core+held else 1 if t in disclosures else 2, -waiting.get(t, 0), t
        ))
        filings=refresh_index(priority,ciks or {},session)
        provider.filing_dates=filings
        provider.verified_statements=reusable_statements(session,filings,annual_repairs)
        provider.disclosed={}
        for t in tickers:
            item=disclosures.get(t)
            listing=directory.get(t,{})
            if not item or not listing.get("market_cap") or not listing.get("price"):continue
            issuer=filings.get(t,{})
            if not eligible(item,issuer,session):continue
            provider.disclosed[t]=listing
            provider.verified_statements[t]=[dict(r) for r in item["rows"]]
        uncached.sort(key=lambda t: 0 if t in core+held else 1 if t in provider.disclosed else 2)
        request_order={t:i for i,t in enumerate(uncached,1)}
    services.stats["verified_statements"]=len(getattr(provider,"verified_statements",{}))
    services.stats["filing_checks"]=sum(filings.get(t,{}).get("checked")==session for t in tickers) if session else 0
    services.stats["filing_index_checks"] = sum(
        filings.get(t, {}).get("checked") == session and bool(filings[t].get("index_sha256"))
        for t in tickers if t in filings
    )
    collect(uncached,6)
    limited=[t for t,reason in failures.items() if reason=="RATE_LIMITED_RETRY"]
    for delay in (60,120):
        if not limited:break
        time.sleep(delay)
        services.stats["probes"]+=1
        probe,hit=yahoo(limited[0])
        if hit:continue
        accept(probe)
        collect(limited[1:],2)
        limited=[t for t,reason in failures.items() if reason=="RATE_LIMITED_RETRY"]
    exhausted=any(reason=="RATE_LIMITED_RETRY" for reason in failures.values())
    services.stats["reviewed_submissions"] = sum(
        bool(filings.get(t, {}).get("submissions_sha256"))
        and filings[t].get("checked") == session for t in tickers
    )
    retry = []
    for t,result in accepted.items():
        if session:
            latest_periods[t]=reconcile_dates(result,filings.get(t,{}),session)
            if t in provider.disclosed and replace_statements(result,disclosures[t],session):
                item=disclosures[t]
                supplements[t]=disclosure_evidence(item)
                latest_periods[t]=item["end"]
                listed=directory[t]
                last=result.daily_bars[-1]
                if abs(last["close_price"]/listed["price"]-1)>.01:
                    quote_holds[t]=True
                # ADR valuation uses the traded US line, not the issuer's ordinary share count.
                last["market_cap"]=listed["market_cap"]
                supplements[t]["listed_units"]=round(last["market_cap"]/last["close_price"])
                supplements[t]["reported_diluted"]=item["rows"][0]["shares_diluted"]
            if (not exhausted and t in reused and t not in supplements
                    and not current_statement(result, session, latest_periods[t])):
                retry.append(t)

    # Refresh only incomplete inputs, with the same budgets and throttle as new requests.
    # A failed or stale refresh must never overwrite an accepted price or remove a hold.
    if retry:
        def keep_improvement(new):
            nonlocal count
            t = new.ticker
            if t not in reused or not usable(new):
                return
            reconcile_dates(new, filings.get(t, {}), session)
            if verified_replacement(accepted[t], new, session, latest_periods[t]):
                count += len(new.daily_bars) - len(accepted[t].daily_bars)
                accepted[t] = new
                reused.pop(t)
                services.stats["statement_repaired"] += 1

        retry.sort(key=lambda t: (-waiting.get(t, 0), t))
        deferred = collect_batches(retry, 3, fetch, keep_improvement, services)
        services.stats["statement_retried"] = len(retry) - len(deferred)
        exhausted = exhausted or bool(deferred) or bool(services.rows["Yahoo"]["limited"])

    for t,result in accepted.items():
        if session:
            from app.filing_index import restore_annual_rows
            recovered=[] if t in supplements else restore_annual_rows(result,annual_repairs.get(t,{}))
            if recovered:restored[t]=recovered
            accepted[t]=result
        supplement_filing(result,result.daily_bars[-1]["trade_date"])
    if session and history_dir() and not exhausted and not services.rows["Yahoo"]["limited"]:
        from app.earnings_calendar import refresh
        refresh({t:r for t,r in accepted.items() if dates[t]==session}, session, services)
    from app.sec_facts import enrich
    evidence=enrich(accepted,filings,session,history_dir(),services) if session else {}
    services.stats["incremental"]=sum(bool((getattr(r,"security",None) or {}).get("incremental")) for t,r in accepted.items() if t not in reused)
    services.stats["interim_review_qualified"] = sum(
        bool(row.get("interim_review")) for row in supplements.values()
    )
    services.stats["reviewed_statement_qualified"] = sum(
        bool(row.get("reviewed_through")) for row in supplements.values()
    )
    services.stats["close_repairs"] = sum(
        bool((getattr(r, "security", None) or {}).get("close_repaired"))
        for t, r in accepted.items() if t not in reused
    )
    services.stats["screen_metadata"] = sum(
        bool((getattr(r, "security", None) or {}).get("screen_metadata"))
        for t, r in accepted.items() if t not in reused
    )
    for t,result in accepted.items():
        sources[t]=getattr(result,"source","yfinance")
        bars=result.daily_bars
        last=bars[-1]
        # The cache is a source input. Reconcile the public price independently on
        # every pass, without turning yesterday's correction into a vendor quote.
        if t not in reused and t not in supplements: cache.save(result,_now_utc())
        if session and dates[t]==session and last.get("close_price"):
            from app.public_sources import exchange_close
            from app.market_policy import FOCUS
            prev=bars[-2]["close_price"] if len(bars)>1 else None
            price=last["close_price"]
            if sources[t]=="fmp" or t in FOCUS or not prev or abs(price/prev-1)>.25:
                independent=None
                name="Nasdaq"
                if services.reserve(name):
                    independent=exchange_close(t,session)
                    services.record(name,bool(independent))
                if not independent:
                    independent,name=services.alternate_close(t,session)
                if independent:comparisons[t]=name
                provider_prices[t]=price
                if independent:official[t]=independent
                if (independent and name == "Nasdaq" and sources[t] == "yfinance"
                        and not last["low_price"] <= independent <= last["high_price"]):
                    proof = closing_extreme(
                        t, last, (screen_rows or {}).get(t), session, independent, observed_at
                    )
                    if proof:
                        close_range_repairs[t] = proof
                        last[proof["field"]] = independent
                if not independent or abs(independent-price)/independent>.01:
                    quote_holds[t]=True
                elif last["low_price"]<=independent<=last["high_price"]:
                    # The research return series must match the provider's own
                    # adjusted history, including on a retry served from SQLite.
                    if independent != price:
                        provider_closes[t] = [price, last.get("adj_close")]
                    for key in ("market_cap","adj_close"):
                        if last.get(key):last[key]*=independent/price
                    last["close_price"]=independent
                    sources[t]=name
                else:quote_holds[t]=True
        _upsert_provider_result(conn,result)
    if history_dir():
        for t,res in accepted.items():
            sector=(getattr(res,"security",None) or {}).get("gics_sector")
            if sector and sector!="Unknown":sectors[t]=sector
        sector_file.parent.mkdir(parents=True,exist_ok=True)
        sector_file.write_text(json.dumps(sectors))
    return {
        "request_order":request_order,"restored":restored,
        "opening_extremes":{t:r.security["opening_extreme"] for t,r in accepted.items()
                             if (getattr(r, "security", None) or {}).get("opening_extreme")},
        "supplements":supplements,
        "service_report":services.summary(),"sec_fields":evidence,"comparisons":comparisons,
        "official":official,"quote_holds":quote_holds,"provider_prices":provider_prices,
        "provider_closes":provider_closes,"close_range_repairs":close_range_repairs,
        "research_fields":{t:{k:(getattr(r,"security",None) or {}).get(k) for k in ("spread_bps","bid_time","ask_time","eps_forward","eps_period","next_consensus","event","event_info","split_ratio","dividend")} for t,r in accepted.items()},
        "cached_inputs": reused,
        "latest_periods":latest_periods,"sources":sources,
        "batch_tickers_attempted": len(tickers),
        "tickers_with_bars": len(dates),
        "bars_ingested": count,
        "pit_fetched_live": len(dates)-len(reused),
        "pit_baseline_proxy": 0,
        "quote_dates": dates,
        "failures": failures,
        "dynamic_discoveries_ingested": len(set(discovered) & dates.keys()),
    }


def run_full_market_scan(
    conn: sqlite3.Connection,
    trigger_type: str = "MANUAL_SWEEP",
    scope: str = "US_FULL_MARKET",
    batch_limit: int = 35,
    live_network: bool = True,
) -> dict[str, Any]:
    """
    Execute a GENUINE 2-Pass 100% Full US Market Sweep:
      Pass 1: Evaluate 100% of ALL ~7,351 NYSE / Nasdaq / AMEX equities via paginated yf.screen
              (computing exact full-market breadth & discovering top Stage 2 + Value candidates).
      Pass 2: Download 2y OHLCV + PIT financials for top newly discovered winners + core leaders,
              then run the full Point-in-Time Dual-Engine Forensic + VCP scoring pipeline.
    """
    now = _now_utc()
    started_iso = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    today_date = now.strftime("%Y-%m-%d")

    sched_row = conn.execute("SELECT * FROM scan_schedule_config WHERE id = 1").fetchone()
    freq_mode = sched_row["frequency_mode"] if sched_row else "DAILY_CLOSE"
    pol_row = conn.execute("SELECT regime_override FROM risk_control_policy WHERE id = 1").fetchone()
    override = pol_row["regime_override"] if pol_row else None

    sec_info = fetch_sec_exchange_universe(live_network=live_network)
    full_audit = scan_all_us_exchange_equities(live_network=live_network)
    market_bars = {}
    regime = evaluate_market_regime(conn, live_network=live_network, override=override,
                                    as_of=full_audit.get("quote_reference_session"), market_bars=market_bars)
    full_audit["spy_total"]=regime.get("spy_total")
    from app.trader_lab import trend_signal
    regime = dict(regime)
    p10_index = regime.pop("p10_index", {})
    bill_day=full_audit.get("quote_reference_session")
    from app.benchmarks import treasury_bill
    rates=regime.pop("bill_rates",{})
    if live_network and rates:
        from app.p10_tracking import rates_by_month
        full_audit["p10_rates"] = rates_by_month(rates, sorted(regime.get("spy_prices",{}))) if regime.get("spy_prices") else {}
    if bill_day:
        before=sorted(d for d in rates if d<=bill_day)
        if before and (date.fromisoformat(bill_day)-date.fromisoformat(before[-1])).days<=7:
            regime["etf_discount"]=dict(day=before[-1],pct=rates[before[-1]])
    full_audit["bill"]=treasury_bill(bill_day,rates) if live_network else None
    for key in ("spy_prices","sox_prices"):
        full_audit[key] = regime.pop(key,{})
    if full_audit.get("intraday"):
        closes=full_audit["spy_prices"]
        prior=sorted(d for d in closes if d<bill_day)
        full_audit["spy_total"]=(dict(start=prior[-1], end=bill_day, factor=closes[bill_day]/closes[prior[-1]])
                                 if bill_day in closes and prior else None)
    full_audit["trend10"]=trend_signal(full_audit["spy_prices"],full_audit.get("quote_reference_session") or today_date)

    ingest_stats = {
        "batch_tickers_attempted": 0,
        "tickers_with_bars": 0,
        "bars_ingested": 0,
        "pit_fetched_live": 0,
        "pit_baseline_proxy": 0,
        "dynamic_discoveries_ingested": 0,
    }
    if live_network:
        expected_session = last_close(now)
        session = expected_session if full_audit["quote_reference_session"] == expected_session else None
        ciks=sec_info.get("ciks",{})
        disclosures,funds=load_pack(session,ciks,history_dir())
        # A registered fund has assets and liabilities, but no corporate owner earnings.
        # Keep it in its original screening cohort and route it to the N-PORT risk model.
        candidates=full_audit.get("discovered_candidates",[])
        fund_scores={}
        for item in candidates:
            t=item["ticker"]
            if t not in funds:continue
            item.pop("_metadata", None)
            record=full_audit["decisions"][t]
            record["model"]="NPORT"
            score=fund_score(funds[t],record,session)
            if score:
                fund_scores[t]=dict(**score,name=item.get("company_name",t))
                record.update(deep_status="SCORED",action="HOLD_MONITOR",risk_score=score["score"],close_date=session)
            else:record["deep_status"]="DATA_PENDING"
        full_audit["fund_scores"]=fund_scores
        ingest_stats = _ingest_live_market_batch(
            conn,batch_limit=batch_limit,extra_discovered=[r for r in candidates if r["ticker"] not in funds],
            session=session,ciks=ciks,disclosures=disclosures,
            screen_rows=None if full_audit.get("intraday") or full_audit.get("quote_recovery")
                        else full_audit["decisions"],
        )
        ingest_stats["wyckoff_market"] = market_bars
        if p10_index and session in p10_index:
            ingest_stats["p10_index"] = p10_index
        ingest_stats["batch_tickers_attempted"]+=sum(r["ticker"] in funds for r in candidates)
        full_audit["supplements"]=ingest_stats["supplements"]
        for ticker in ingest_stats["supplements"]:
            full_audit["decisions"][ticker]["model"]="SUPPLEMENTAL"
        ingest_stats["service_report"]["stats"].update(funds=len(fund_scores),supplements=len(ingest_stats["supplements"]))

        for ticker, record in full_audit["decisions"].items():
            if ticker in ingest_stats["request_order"]:
                record["queue_position"]=ingest_stats["request_order"][ticker]
            if ticker in ingest_stats["restored"]:
                record["restored_annual"]=ingest_stats["restored"][ticker]
            if ticker in ingest_stats["quote_dates"]:
                record["deep_status"] = "INGESTED"
                record["close_date"] = ingest_stats["quote_dates"][ticker]
                if ticker in ingest_stats["cached_inputs"]:
                    record["input_observed_at"] = ingest_stats["cached_inputs"][ticker]
            elif ticker in ingest_stats["failures"]:
                record["deep_status"] = ingest_stats["failures"][ticker]
        full_audit["service_report"]=ingest_stats["service_report"]
        full_audit["sec_fields"]=ingest_stats["sec_fields"]
        full_audit["comparisons"]=ingest_stats["comparisons"]
        full_audit["cache_hits"]=len(ingest_stats["cached_inputs"])
        full_audit["annual_recoveries"]=sum(map(len,ingest_stats["restored"].values()))
        full_audit["deep_attempted"] = ingest_stats["batch_tickers_attempted"]
        full_audit["deep_failed"] = len(ingest_stats["failures"])
    if live_network:
        dates = ingest_stats["quote_dates"]
        if not dates:
            raise RuntimeError("No fresh financials and closes. Previous published observation retained.")
        session = Counter(dates.values()).most_common(1)[0][0]
        root=history_dir()
        reference=reference_for_day(session,root) if root else {"date":session,"groups":{},"members":{}}
        full_audit["reference"]=reference
        full_audit["latest_periods"]=ingest_stats["latest_periods"]
        full_audit["session_confirmed"] = session == full_audit["quote_reference_session"] == expected_session
        current={t for t,d in dates.items() if d==session}
        pipe_res = run_scoring_pipeline(conn,as_of_date=session,universe=current,
              reference=reference,latest_periods=ingest_stats["latest_periods"])
        if root:
            path=root/"references"/(session+".json")
            path.parent.mkdir(parents=True,exist_ok=True)
            if not path.exists() and full_audit["session_confirmed"]:
                path.write_text(json.dumps(reference,allow_nan=False))
        full_audit["reference"]={"date":session,"groups":reference["groups"],"samples":reference["samples"],
                                 "ranking_count":len(reference["ranking_members"])}
    else:
        pipe_res = run_scoring_pipeline(conn)
    as_of_date = pipe_res.get("as_of_date") or today_date

    v_rows = conn.execute(
        """
        SELECT v.ticker, v.gate_status, v.total_score, v.price_to_iv_ratio, v.action_signal,
               v.piotroski_f_score, s.company_name, s.gics_sector,
               m.rs_rank, m.trend_template_pass, m.vcp_score_100, m.vcp_pass,
               m.pivot_price, m.stop_loss, d.close_price, d.market_cap
        FROM valuation_and_scores v
        JOIN securities s ON s.ticker = v.ticker
        LEFT JOIN mm_signals m ON m.ticker = v.ticker AND m.as_of_date = v.as_of_date
        LEFT JOIN daily_market_data d ON d.ticker = v.ticker AND d.trade_date = v.as_of_date
        WHERE v.as_of_date = ?
        """,
        (as_of_date,),
    ).fetchall()

    liquid_cnt = 0
    stage2_cnt = 0
    vcp_cnt = 0
    forensic_cnt = 0
    value_buy_cnt = 0
    prime_cnt = 0
    top_candidates: list[dict[str, Any]] = []

    for r in v_rows:
        rd = dict(r)
        if live_network:
            ticker = rd["ticker"]
            if ingest_stats["quote_dates"].get(ticker) != as_of_date:
                continue
            record = full_audit["decisions"].get(ticker)
            if record is not None:
                record["deep_status"] = "DATA_PENDING" if rd["gate_status"]=="DATA_PENDING" else "SCORED"
                record["action"] = rd["action_signal"]
            if ticker in ingest_stats["quote_holds"] or ticker in ingest_stats["supplements"]:continue
        if rd["gate_status"] != "EXCLUDED_LIQUIDITY":
            liquid_cnt += 1
        if rd["gate_status"] in ("PASS", "SECTOR_ROUTED"):
            forensic_cnt += 1
        if rd.get("trend_template_pass") == 1:
            stage2_cnt += 1
        if rd.get("trend_template_pass") == 1 and rd.get("vcp_pass") == 1:
            vcp_cnt += 1
        if rd["action_signal"] in ("STRONG_BUY", "ACTIONABLE_BUY"):
            value_buy_cnt += 1
        res = classify_resonance(rd, rd)
        if res["quadrant"] == "PRIME_RESONANCE":
            prime_cnt += 1
        if rd["gate_status"] in ("PASS", "SECTOR_ROUTED"):
            top_candidates.append({
                "ticker": rd["ticker"],
                "company_name": rd["company_name"],
                "gics_sector": rd["gics_sector"],
                "price": rd.get("close_price"),
                "quadrant": res["quadrant"],
                "resonance_score": res["resonance_score"],
                "total_score": rd.get("total_score"),
                "rs_rank": rd.get("rs_rank"),
                "vcp_score_100": rd.get("vcp_score_100"),
                "price_to_iv_ratio": rd.get("price_to_iv_ratio"),
                "pivot_price": rd.get("pivot_price"),
                "stop_loss": rd.get("stop_loss"),
            })

    if live_network:
        for record in full_audit["decisions"].values():
            if record.get("deep_status") == "INGESTED":
                record["deep_status"] = "NO_CURRENT_SCORE"
        waiting=waiting_counts()
        for t,r in full_audit["decisions"].items():
            if r["status"]=="QUALIFIED" and r.get("deep_status")!="SCORED":
                r["wait_runs"]=waiting.get(t,0)+1
        full_audit["quote_holds"]=sorted(ingest_stats["quote_holds"])
        full_audit["close_range_repairs"]=ingest_stats["close_range_repairs"]
        full_audit["opening_extremes"]=ingest_stats["opening_extremes"]
        full_audit["provider_prices"]=ingest_stats["provider_prices"]
        full_audit["official"]=ingest_stats["official"]
        full_audit["groups"]=coverage(full_audit)
        full_audit["deep_scored"] = sum(r.get("deep_status") == "SCORED" for r in full_audit["decisions"].values())
        full_audit["macro_close_repairs"] = regime.get("close_repairs", [])
        full_audit["ranking_ready"]=bool(regime.get("regime_verified")) and not full_audit.get("quote_recovery") and full_audit["session_confirmed"] and all(
            r["fraction"] is not None and r["fraction"]>=MIN_COVERAGE and (r["company_fraction"] or 0)>=MIN_COVERAGE for r in full_audit["groups"].values())
        approved=[t for t,rec in full_audit["decisions"].items() if rec.get("deep_status")=="SCORED"
                  and not rec.get("model") and t not in ingest_stats["quote_holds"]]
        if regime["market_side"]=="BEAR":
            from app.regime_model import defensive_ok
            from app.trader_lab import daily_changes
            changes=daily_changes(full_audit.get("spy_prices",{}),session)
            approved_set=set(approved)
            series={}
            for symbol,stamp,px in conn.execute(
                "SELECT ticker, trade_date, adj_close FROM daily_market_data WHERE trade_date BETWEEN ? AND ? ORDER BY trade_date",
                (min(sorted(changes)[-61:],default=session),session)):
                if symbol in approved_set and px and px>0:
                    series.setdefault(symbol,[]).append((stamp,px))
            approved=[symbol for symbol, prices in series.items() if defensive_ok(
                {d:v/prices[i-1][1]-1 for i,(d,v) in enumerate(prices) if i},changes,session)]
            approved_set=set(approved)
            top_candidates=[row for row in top_candidates if row["ticker"] in approved_set]
        allow_entries=not full_audit.get("intraday") and full_audit["ranking_ready"] and regime["new_entries_allowed"] and regime["source"]=="YAHOO_FINANCE_LIVE"
        allow_entries=allow_entries and regime.get("regime_verified",False) and regime.get("macro_day")==session
        full_audit["entry_ready"]=bool(allow_entries)
        conn.execute("INSERT OR REPLACE INTO session_entry_policy VALUES (?,?,?)",(as_of_date,int(allow_entries),json.dumps(approved)))
        if not allow_entries:
            top_candidates=[]
            value_buy_cnt=prime_cnt=0
    top_candidates.sort(
        key=lambda x: (1 if x["quadrant"] == "PRIME_RESONANCE" else 0, x.get("resonance_score") or 0.0),
        reverse=True,
    )
    top_candidates = top_candidates[:15]

    done_now = _now_utc()
    completed_iso = done_now.strftime("%Y-%m-%dT%H:%M:%SZ")
    next_iso = _compute_next_scan_iso(done_now, freq_mode)

    regime_with_audit = {
        **regime,
        "full_market_audit": full_audit,
    }

    cur = conn.execute(
        """
        INSERT INTO market_scan_runs (
            scan_date, started_at, completed_at, trigger_type, universe_scope,
            sec_exchange_total, liquid_universe_count, stage2_pass_count,
            vcp_ready_count, forensic_pass_count, value_buy_count, prime_resonance_count,
            market_regime, regime_snapshot_json, top_candidates_json
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            today_date,
            started_iso,
            completed_iso,
            trigger_type,
            scope,
            int(full_audit["total_exchange_equities"] or sec_info["total_listed"]),
            liquid_cnt,
            stage2_cnt,
            vcp_cnt,
            forensic_cnt,
            value_buy_cnt,
            prime_cnt,
            regime["regime"],
            json.dumps(regime_with_audit),
            json.dumps(top_candidates),
        ),
    )

    conn.execute(
        """
        UPDATE scan_schedule_config
        SET universe_scope = ?, last_scan_date = ?, last_scan_at = ?, next_scan_at = ?
        WHERE id = 1
        """,
        (scope, today_date, completed_iso, next_iso),
    )

    return {
        "scan_id": cur.lastrowid,
        "scan_date": today_date,
        "started_at": started_iso,
        "completed_at": completed_iso,
        "next_scan_at": next_iso,
        "trigger_type": trigger_type,
        "universe_scope": scope,
        "as_of_date": as_of_date,
        "full_market_audit": full_audit,
        "funnel": {
            "sec_exchange_total": int(full_audit["total_exchange_equities"] or sec_info["total_listed"]),
            "sec_all_filers": int(sec_info["all_filers"]),
            "sec_exchanges": sec_info["exchanges"],
            "pass1_evaluated_total": int(full_audit["tickers_actually_evaluated"]),
            "pass1_liquid_total": int(full_audit["full_market_funnel"]["liquid_pool"]),
            "pass1_stage2_pre": int(full_audit["full_market_funnel"]["stage2_pre_pass"]),
            "pass1_value_pre": int(full_audit["full_market_funnel"]["value_pre_pass"]),
            "pass1_dual_pre": int(full_audit["full_market_funnel"]["dual_pre_pass"]),
            "scanned_universe_count": len(v_rows),
            "liquid_universe_count": liquid_cnt,
            "stage2_pass_count": stage2_cnt,
            "forensic_pass_count": forensic_cnt,
            "vcp_ready_count": vcp_cnt,
            "value_buy_count": value_buy_cnt,
            "prime_resonance_count": prime_cnt,
        },
        "regime": regime,
        "ingestion": ingest_stats,
        "top_candidates": top_candidates,
    }


def ensure_daily_scan_executed(conn: sqlite3.Connection, live_network: bool = False) -> dict[str, Any]:
    """Guarantee at least 1 automated market scan executes every UTC calendar day when enabled."""
    sched = conn.execute("SELECT * FROM scan_schedule_config WHERE id = 1").fetchone()
    if not sched:
        return {"ran": False, "reason": "NO_SCHEDULE_ROW"}
    if sched["enabled"] != 1:
        return {"ran": False, "reason": "SCHEDULE_DISABLED"}

    now = _now_utc()
    today_date = now.strftime("%Y-%m-%d")
    now_iso = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    last_dt = sched["last_scan_date"]
    next_at = sched["next_scan_at"]

    due = (last_dt != today_date) or (next_at is not None and next_at <= now_iso)
    if not due:
        return {"ran": False, "reason": "ALREADY_SCANNED_TODAY", "last_scan_date": last_dt, "next_scan_at": next_at}

    res = run_full_market_scan(
        conn,
        trigger_type="DAILY_AUTO",
        scope=sched["universe_scope"] or "US_FULL_MARKET",
        batch_limit=45,
        live_network=live_network,
    )
    return {"ran": True, "scan": res}


def get_scanner_status(conn: sqlite3.Connection, live_regime: bool = False) -> dict[str, Any]:
    sched = dict(conn.execute("SELECT * FROM scan_schedule_config WHERE id = 1").fetchone())
    pol = dict(conn.execute("SELECT regime_override FROM risk_control_policy WHERE id = 1").fetchone())
    runs_raw = conn.execute(
        "SELECT * FROM market_scan_runs ORDER BY scan_id DESC LIMIT 10"
    ).fetchall()

    runs = []
    for r in runs_raw:
        d = dict(r)
        d["regime_snapshot"] = json.loads(d.pop("regime_snapshot_json") or "{}")
        d["top_candidates"] = json.loads(d.pop("top_candidates_json") or "[]")
        runs.append(d)

    latest = runs[0] if runs else None
    sec_info = fetch_sec_exchange_universe(live_network=False)
    regime = evaluate_market_regime(conn, live_network=live_regime, override=pol.get("regime_override"))

    today_date = _now_utc().strftime("%Y-%m-%d")
    scans_today = conn.execute(
        "SELECT COUNT(*) AS c FROM market_scan_runs WHERE scan_date = ?",
        (today_date,),
    ).fetchone()["c"]

    return {
        "schedule": {
            "enabled": bool(sched["enabled"]),
            "frequency_mode": sched["frequency_mode"],
            "min_scans_per_day": sched["min_scans_per_day"],
            "preferred_utc_hour": sched["preferred_utc_hour"],
            "preferred_utc_minute": sched["preferred_utc_minute"],
            "universe_scope": sched["universe_scope"],
            "last_scan_date": sched["last_scan_date"],
            "last_scan_at": sched["last_scan_at"],
            "next_scan_at": sched["next_scan_at"],
            "scans_completed_today": scans_today,
            "daily_quota_met": scans_today >= int(sched["min_scans_per_day"] or 1),
        },
        "sec_universe": sec_info,
        "regime": regime,
        "latest_run": latest,
        "recent_runs": runs,
    }
