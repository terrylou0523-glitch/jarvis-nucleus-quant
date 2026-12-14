"""Build a fresh self-contained J.A.R.V.I.S. NUCLEUS v3 iPhone 16 Pro PWA bundle.

Executes a genuine 100% full-US-market Pass-1 scan (NYSE/Nasdaq/AMEX), Pass-2
deep PIT/VCP scoring for dynamically discovered winners, live Global Macro &
News Impact refresh, and injects the updated snapshot into the static PWA.
"""
from __future__ import annotations

import argparse
import gzip
import json
import shutil
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_DIR))

import yfinance as yf  # noqa: E402

from datetime import date
import statistics
import hashlib
import os
from app.public_sources import research_candidates, exchange_close, filing_evidence, saved_source, reconcile_filings, persist_source
from app.scan_archive import publish_observations
from app.trader_lab import stock_inputs
from app.filing_signals import filing_watch, issuer_note, challenge
from app.market_policy import peer_group, FOCUS
from app.value_core import dcf_cash_flow
from app.ai_analyst import generate_macro_ai_brief, generate_stock_ai_memo  # noqa: E402
from app.backtester import WalkForwardBacktester, compute_expectancy_matrices, run_markov_monte_carlo  # noqa: E402
from app.db import get_connection, init_db  # noqa: E402
from app.macro_news import GLOBAL_MACRO_ASSETS, SECTOR_ETFS  # noqa: E402
from app.main import (  # noqa: E402
    api_macro_overview,
    bootstrap_database,
    get_overview,
    get_portfolio,
    get_screener,
    get_stock_deep_dive,
)
from app.market_scanner import get_scanner_status, run_full_market_scan  # noqa: E402
from app.risk_control import compute_risk_dashboard  # noqa: E402
from app.system_portfolio import run_system_portfolio_simulation  # noqa: E402


def _patch_missing_quotes(macro_overview: dict) -> dict:
    """Fill any sector/macro symbols that timed out in batch download using per-ticker lookup."""
    have_sec = {x["symbol"] for x in macro_overview.get("sector_rotation", [])}
    have_mac = {x["symbol"] for x in macro_overview.get("global_macro", [])}
    sector_specs = [(sym, label, "Sector", "$") for sym, label in SECTOR_ETFS]
    missing = [s for s in sector_specs if s[0] not in have_sec] + [
        s for s in GLOBAL_MACRO_ASSETS if s[0] not in have_mac
    ]
    if not missing:
        return macro_overview

    def _fetch_one(spec: tuple[str, str, str, str]) -> dict | None:
        sym, label, grp, unit = spec
        try:
            hist = yf.Ticker(sym).history(period="3mo", auto_adjust=True)
            if hist is None or hist.empty:
                return None
            closes = hist["Close"].dropna()
            if len(closes) < 2:
                return None
            px = float(closes.iloc[-1])
            p1 = float(closes.iloc[-2])
            p1m = float(closes.iloc[-min(22, len(closes))])
            sma50 = float(closes.tail(50).mean())
            sma200 = float(closes.tail(200).mean())
            return {
                "symbol": sym,
                "label": label,
                "group": grp,
                "unit": unit,
                "price": round(px, 2),
                "chg_1d_pct": round(((px / p1) - 1.0) * 100.0, 2) if p1 else 0.0,
                "chg_1m_pct": round(((px / p1m) - 1.0) * 100.0, 2) if p1m else 0.0,
                "sma50": round(sma50, 2),
                "sma200": round(sma200, 2),
                "above_50sma": px >= sma50,
                "above_200sma": px >= sma200,
                "dist_days_20d": None,
            }
        except Exception:
            return None

    with ThreadPoolExecutor(max_workers=6) as ex:
        results = [r for r in ex.map(_fetch_one, missing) if r]
    for r in results:
        if r["group"] == "Sector":
            macro_overview.setdefault("sector_rotation", []).append(r)
        else:
            macro_overview.setdefault("global_macro", []).append(r)
    if "sector_rotation" in macro_overview:
        macro_overview["sector_rotation"].sort(key=lambda x: x.get("chg_1m_pct", 0.0), reverse=True)
    return macro_overview


def build_pages_bundle(out_dir: Path, live_network: bool = True, batch_limit: int = 24, scan_result: dict | None = None) -> None:
    if live_network:
        init_db()
    else:
        bootstrap_database()
    with get_connection() as conn:
        scan_res = scan_result or run_full_market_scan(
            conn,
            trigger_type="DAILY_AUTO_PAGES",
            scope="US_FULL_MARKET",
            batch_limit=batch_limit,
            live_network=live_network,
        )
        quote_dates = scan_res["ingestion"].get("quote_dates", {})
        if live_network and not quote_dates:
            raise RuntimeError("No verified equity closes and financials available")
        scanner_status = get_scanner_status(conn, live_regime=live_network)
        risk_dash = compute_risk_dashboard(conn, live_regime=live_network)
        sys_ports = {}
        bt = {}
        if not live_network:
            for mode in ("RESONANCE", "VALUE", "MM_VCP"):
                sp = run_system_portfolio_simulation(
                    conn, strategy_mode=mode, initial_capital=100000.0, lookback_days=65, persist=(mode == "RESONANCE")
                )
                eq_curve = sp.pop("equity_curve", []) or []
                sp["curve_pts"] = [[pt["date"][5:], pt["equity"]] for pt in eq_curve]
                sys_ports[mode] = sp

            bt_runner = WalkForwardBacktester(conn)
            bt = {}
            for strat_key, prog in (
                ("RESONANCE", True),
                ("MM_PROGRESSIVE", True),
                ("MM_FIXED_1PCT", False),
                ("VALUE_COMPOSITE", False),
            ):
                raw_bt = bt_runner.run(
                    mode=strat_key,
                    use_progressive_risk=prog,
                    slippage_bps=10.0,
                    lookback_days=65,
                )
                bt[strat_key] = {
                    "total_return_pct": raw_bt.get("total_return_pct", 0.0),
                    "max_drawdown_pct": raw_bt.get("max_drawdown_pct", 0.0),
                    "win_rate_pct": raw_bt.get("win_rate_pct", 0.0),
                    "avg_loss_r": raw_bt.get("avg_loss_r", 0.0),
                    "expectancy_r": raw_bt.get("expectancy_r", 0.0),
                    "delisted": raw_bt.get("delisted_tickers_included", []),
                    "curve": [[pt["date"][5:], pt["equity"]] for pt in (raw_bt.get("equity_curve") or [])],
                }

    overview = get_overview()
    as_of = overview["as_of_date"]
    portfolio = get_portfolio()
    overview["open_positions_count"] = 0
    overview["unacknowledged_alerts_count"] = 0
    portfolio = {
        "as_of_date": as_of,
        "risk_manager": {
            **(portfolio.get("risk_manager") or {}),
            "consecutive_wins": 0,
            "consecutive_losses": 0,
            "closed_trades": [],
        },
        "positions": [],
        "alerts": [],
    }
    macro_overview = _patch_missing_quotes(api_macro_overview(live_network=live_network))
    macro_brief = generate_macro_ai_brief(macro_overview)

    # Sync live regime across scanner_status and risk_dashboard if available
    idx_map = {x["symbol"]: x for x in macro_overview.get("indices", [])}
    if "SPY" in idx_map and "^VIX" in idx_map and not macro_overview.get("baseline_indices"):
        spy = idx_map["SPY"]
        vix = idx_map["^VIX"]
        b200 = float(macro_overview.get("full_market_breadth", {}).get("pct_above_200sma", 50.0))
        if (not spy.get("above_200sma")) or float(vix.get("price", 15)) >= 24.0 or b200 < 35.0:
            reg_code, max_g, mult, allow, lbl = (
                "BEAR_LOCKDOWN", 20.0, 0.25, False, "空頭封鎖 · 禁止開新倉 (20% 防守上限)"
            )
        elif (not spy.get("above_50sma")) or float(vix.get("price", 15)) >= 18.0 or b200 < 50.0:
            reg_code, max_g, mult, allow, lbl = (
                "VOLATILE_CAUTION", 55.0, 0.5, True, "震盪警戒 · 減半注碼 (55% 總倉上限)"
            )
        else:
            reg_code, max_g, mult, allow, lbl = (
                "BULL_CONFIRMED", 100.0, 1.0, True, "多頭確認 · 全額出擊模式"
            )
        live_reg = {
            "source": "YAHOO_FINANCE_LIVE",
            "spy_close": spy["price"],
            "spy_sma50": spy["sma50"],
            "spy_sma200": spy["sma200"],
            "qqq_close": idx_map.get("QQQ", {}).get("price", 0),
            "qqq_sma50": idx_map.get("QQQ", {}).get("sma50", 0),
            "iwm_close": idx_map.get("IWM", {}).get("price", 0),
            "vix_close": vix["price"],
            "dist_days_20d": spy.get("dist_days_20d", 0),
            "breadth_above_200sma_pct": b200,
            "natural_regime": reg_code,
            "regime": reg_code,
            "override_active": False,
            "max_gross_exposure_pct": max_g,
            "risk_multiplier": mult,
            "new_entries_allowed": allow,
            "label_zh": lbl,
        }
        scan_res["regime"]=live_reg
        scanner_status["regime"] = live_reg
        risk_dash["regime"] = live_reg

    presets = {}
    for p in ("COMPOSITE_ALPHA", "MAGIC_FORMULA", "ACQUIRERS_MULTIPLE", "TRENDING_VALUE", "QUALITY_COMPOUNDER", "DEEP_VALUE_NETNET"):
        scr = get_screener(mode="value", preset=p, sector="ALL", as_of_date=as_of, only_forensic_pass=False, only_actionable=False, min_market_cap=0, min_dollar_vol=0)
        presets[p] = [r["ticker"] for r in scr["rows"]]

    st2_keys = [
        "1_price_gt_sma150_200", "2_sma150_gt_sma200", "3_sma200_uptrend_1m", "4_sma50_gt_sma150_200",
        "5_price_gt_sma50", "6_above_52w_low", "7_within_25pct_52w_high", "8_rs_rank_ge_70",
    ]

    all_rows = get_screener(mode="resonance", preset="COMPOSITE_ALPHA", sector="ALL", as_of_date=as_of, only_forensic_pass=False, only_actionable=False, min_market_cap=0, min_dollar_vol=0)["rows"]
    filing_path = out_dir/"history"/"filing-dates.json"
    filing_index = json.loads(filing_path.read_text()) if live_network and filing_path.exists() else {}
    visit_path=out_dir/"history"/"filing-rotation.json"
    visits=json.loads(visit_path.read_text()) if live_network and visit_path.exists() else {}
    if visits.get("day")==as_of:
        extra={t:c for t,c in visits["targets"].items() if str(filing_index.get(t,{}).get("cik"))==str(c)}
    else:
        extra=research_candidates(all_rows,filing_index,as_of,visited=visits.get("visited",{}))
        if live_network:
            visit_path.parent.mkdir(parents=True,exist_ok=True)
            visited=visits.get("visited",{})
            visited.update(dict.fromkeys(extra,as_of))
            visit_path.write_text(json.dumps(dict(day=as_of,targets=extra,visited=visited)))
    targets = set(FOCUS) | set(extra)
    stocks_payload = {}
    statements = {}
    marks = {}
    for row in all_rows:
        tk = row["ticker"]
        if live_network and (quote_dates.get(tk) != row["quote_date"] or row["quote_date"]!=as_of):
            continue
        dd = get_stock_deep_dive(tk, as_of_date=as_of)
        v = dd["valuation"]
        m = dd["mm_signal"] or {}
        res_full = dd["research"] or {}
        moat = res_full.get("moat") or {}
        pb = res_full.get("playbook") or {}
        hist = dd.get("price_history") or []
        tail_bars = hist[-61:]
        if not hist:
            continue
        last = hist[-1]
        previous = hist[-2]["close_price"] if len(hist)>1 else None
        hold = not previous or abs(last["close_price"]/previous-1) > .25
        independent = None
        prior = saved_source(out_dir,tk,as_of) if live_network and tk in targets else {}
        comparison_source = None
        if live_network and (hold or tk in {"KLAC","AAPL","NVDA"}):
            independent = scan_res["ingestion"].get("official",{}).get(tk)
            if not independent and tk not in scan_res["ingestion"].get("quote_holds",{}):
                independent=exchange_close(tk,last["trade_date"])
            comparison_source = "NASDAQ_CLOSE" if independent is not None else None
            checked_by=scan_res["ingestion"].get("comparisons",{}).get(tk)
            if checked_by and checked_by!="Nasdaq":comparison_source=checked_by
            if independent is None and prior.get("day")==last["trade_date"] and prior.get("nasdaq_close"):
                independent=prior["nasdaq_close"]
                comparison_source="NASDAQ_ARCHIVED_SAME_DATE"
            hold = independent is None or abs(independent-last["close_price"])/max(independent,.01) > .01
        hold = hold or tk in scan_res["ingestion"].get("quote_holds",{})
        marks[tk] = dict(open=last["open_price"], low=last["low_price"], close=last["close_price"], hold=hold)
        dated_returns = {b["trade_date"]:round(b["adj_close"]/a["adj_close"]-1,7)
                         for a,b in zip(tail_bars,tail_bars[1:]) if a.get("adj_close") and b.get("adj_close")}
        tail_bars = hist[-60:]

        pit_fin = dd.get("pit_financials") or []
        statements[tk] = pit_fin
        stmt = pit_fin[0] if pit_fin else {}
        shares_dil = max(float(row["market_cap"] / row["price"]) if row["market_cap"] and row["price"] else float(stmt.get("shares_diluted") or 1.0), 1.0)
        oe_ps = dcf_cash_flow(stmt, [r for r in pit_fin if r["period_type"] == "FY"], row["is_cyclical"], shares_dil)
        net_cash_ps = round(
            (float(stmt.get("cash_and_equiv") or 0.0) - float(stmt.get("total_debt") or 0.0)) / shares_dil,
            4,
        ) if stmt else 0.0
        cagr = round(float(v["fcf_cagr_5y"] if v.get("fcf_cagr_5y") is not None else 0.05), 4)
        avail_dt = stmt.get("available_date") or as_of

        p_details = v.get("piotroski_details") or {}
        f_bits = "".join("1" if (p_details.get(f"F{i}") or {}).get("pass") else "0" for i in range(1, 10))
        t_checks = m.get("trend_checks") or {}
        st2_bits = "".join("1" if t_checks.get(k) else "0" for k in st2_keys)
        beneish_comps = {
            bk: round(float(bv), 3)
            for bk, bv in ((dd.get("beneish_breakdown") or {}).get("components") or {}).items()
            if bv is not None
        }
        waves = [
            [w["wave_num"], w["depth_pct"], w["peak_price"], w["trough_price"]]
            for w in (m.get("swing_waves") or [])
        ]

        audit=scan_res["full_market_audit"]
        security=dd["security"]
        reference=audit.get("reference",{}).get("samples",{}).get(tk,{})
        annual=[x for x in pit_fin if x["period_type"]=="FY"]
        growth=None
        cashflow_growing=False
        if (len(annual)>=2 and all(y.get("filing_date") for y in annual[:2])
            and 345<=(date.fromisoformat(annual[0]["period_end_date"])-date.fromisoformat(annual[1]["period_end_date"])).days<=385
            and (annual[1].get("net_income") or 0)>0):
            growth=annual[0]["net_income"]/annual[1]["net_income"]-1
            cashflow_growing=annual[0]["cfo"]>annual[1]["cfo"]>0
        fields=scan_res["ingestion"].get("research_fields",{}).get(tk,{})
        marks[tk].update(split=fields.get("split_ratio"),dividend=fields.get("dividend"))
        event=fields.get("event")
        drift=None
        if event:
            post=[b for b in hist if b["trade_date"]>event[0]]
            if 2<=len(post)<=20 and post[0]["adj_close"]:drift=post[-1]["adj_close"]/post[0]["adj_close"]-1
        confidence="樣本有限" if not reference.get("median") or reference.get("historical",0)<3 else "具同行及歷史樣本"
        pending=row["gate_status"]=="DATA_PENDING"
        if pending:confidence="財報待核實"
        stocks_payload[tk] = {
            "row": {
                "ticker": tk,
                "name": row["company_name"],
                "quote_hold": hold,
                "annual_repairs":scan_res["ingestion"].get("restored",{}).get(tk,[]),
                "supplement":audit.get("supplements",{}).get(tk),
                "financial_hold":pending,"peer_group":peer_group(security),"reference":reference,
                "confidence":confidence,"earnings_growth":growth,"cashflow_growing":cashflow_growing,
                **stock_inputs(hist, annual, fields),
                "eps_period":fields.get("eps_period"),
                "eps_forward":fields.get("eps_forward"),"surprise":event[1] if event else None,"post_return":drift,
                "trailing_pe":audit.get("decisions",{}).get(tk,{}).get("pe"),
                "mom3":last["adj_close"]/hist[-64]["adj_close"]-1 if len(hist)>=64 and hist[-64]["adj_close"] else None,
                "volatility":statistics.stdev(dated_returns.values()) if len(dated_returns)>=20 else None,
                "dollar_volume":row.get("avg_daily_vol_30d_usd"),"spread_bps":fields.get("spread_bps"),
                "exchange_close": independent,
                "exchange_close_source": comparison_source,
                "mom_12_2": round(hist[-22]["adj_close"]/hist[-252]["adj_close"]-1,5) if len(hist)>=252 and hist[-252]["adj_close"] else None,
                "sector": row["gics_sector"],
                "price": row["price"],
                "quote_date": row["quote_date"],
                "quote_source": scan_res["ingestion"].get("sources",{}).get(tk,"Yahoo Finance") if live_network else "示範資料",
                "mcap": row["market_cap"],
                "beta": row.get("beta_2y") if row.get("beta_2y") is not None else 1.0,
                "gate": row["gate_status"],
                "flags": row.get("gate_flags") or [],
                "routed_name": v.get("routed_metric_name"),
                "routed_val": v.get("routed_metric_value"),
                "m_score": row["beneish_m_score"],
                "z_score": row["altman_z_score"],
                "sloan": v.get("sloan_accruals"),
                "f_score": row["piotroski_f_score"],
                "roic": v.get("roic_5y_median"),
                "ev_ebit": v.get("ev_ebit"),
                "total_score": row["total_score"],
                "iv_dcf": v.get("iv_dcf"),
                "iv_mult": v.get("iv_multiple"),
                "iv_fcf": v.get("iv_fcf"),
                "iv_base": row["iv_base"],
                "p_iv": row["price_to_iv_ratio"],
                "mos": v.get("mos_required") if v.get("mos_required") is not None else 0.25,
                "action": row["action_signal"],
                "rs": row["rs_rank"],
                "st2": bool(row["trend_template_pass"]),
                "vcp_s": row["vcp_score_100"],
                "vcp_p": bool(row["vcp_pass"]),
                "pivot": m.get("pivot_price") if m.get("pivot_price") is not None else row.get("pivot_price"),
                "low": m.get("last_low") if m.get("last_low") is not None else row.get("last_low"),
                "atr14": m.get("atr14"),
                "stop": m.get("stop_loss") if m.get("stop_loss") is not None else row.get("stop_loss"),
                "shares": m.get("recommended_shares") if m.get("recommended_shares") is not None else row.get("recommended_shares"),
                "quad": row["quadrant"],
                "res_score": row["resonance_score"],
                "avg_vol50": m.get("avg_vol50"),
                "dte": m.get("days_to_earnings") if m.get("days_to_earnings") is not None else row.get("days_to_earnings"),
            },
            "dcfInputs": {
                "gross_margin":stmt["gross_profit"]/stmt["revenue"] if stmt.get("gross_profit") and (stmt.get("revenue") or 0)>0 else None,
                "revenue_ps":stmt["revenue"]/shares_dil if (stmt.get("revenue") or 0)>0 else None,
                "shares_basis":round(shares_dil),
                "shares_source":"市值 ÷ 同日收市價" if row["market_cap"] and row["price"] else "財報攤薄股數",
                "oe_ps": oe_ps,
                "net_cash_ps": net_cash_ps,
                "cagr": cagr,
                "avail_dt": avail_dt,
                "period_end": stmt.get("period_end_date"),
                "period_type": stmt.get("period_type"),
            },
            "returns": dated_returns,
            "fBits": f_bits,
            "st2Bits": st2_bits,
            "beneish": beneish_comps,
            "waves": waves,
            "bars": [
                [b["close_price"], b["sma50"], b["sma150"], b["sma200"], b["volume"]]
                for b in tail_bars
            ],
            "barDates": (
                [tail_bars[0]["trade_date"][5:], tail_bars[-1]["trade_date"][5:]]
                if tail_bars
                else [as_of[5:], as_of[5:]]
            ),
            "res": {
                "filings_url": moat.get("filings_url"),
                "verification_question": moat.get("verification_question"),
                "biz": res_full.get("business_overview", ""),
                "mr": moat.get("rating", "NONE"),
                "ml": moat.get("label", ""),
                "ms": moat.get("sources") or [],
                "mq": moat.get("quant_verification", ""),
                "cat": res_full.get("catalysts") or [],
                "rsk": res_full.get("risks") or [],
                "st": pb.get("strategy_type", ""),
                "hh": pb.get("holding_horizon", ""),
                "hhd": pb.get("holding_horizon_detail", ""),
                "wb": pb.get("recommended_weight_band", ""),
                "steps": pb.get("steps") or [],
                "inv": pb.get("invalidation", ""),
            },
        }

        stock=stocks_payload[tk]
        stock["res"]["challenge"]=challenge(stock["row"],annual)
        # Prior citations may survive rotation only while the most recent published filing matches.
        if live_network and tk not in targets and tk in visits.get("visited",{}):
            index=filing_index.get(tk,{})
            docs=saved_source(out_dir,tk,as_of).get("filings",[])
            current=max((p for p,d,_ in index.get("reports",[]) if d<=as_of),default=None)
            if (docs and current and index.get("checked")==as_of and current==docs[0].get("period")
                    and docs[0].get("method")==3 and "/data/"+str(index.get("cik","")).lstrip("0")+"/" in docs[0]["url"]):
                stock["res"].update(filing_source="SEC_ARCHIVED",filings=docs,watch=filing_watch(docs))
                cache=out_dir/"history"/"research"/(tk+".json")
                if cache.is_file():
                    quotes=json.loads(cache.read_text()).get("memo",{}).get("verified_quotes",[])
                    stock["res"]["verified_quotes"]=[q for q in quotes if any(q["url"]==doc["url"] and
                        q["quote"] in (doc.get("excerpt") or "") for doc in docs)]
        # Reuse already verified evidence and AI text on subsequent scans.

        if live_network and tk in targets:
            reused = all(d.get("method")==3 for d in prior.get("filings",[])) and prior.get("day")==as_of and any(d.get("excerpt") for d in prior.get("filings",[]))
            latest_docs = [] if reused else filing_evidence(tk,as_of,extra.get(tk))
            evidence = reconcile_filings(latest_docs, prior.get("filings",[]),as_of)
            for doc in evidence:
                if doc.get("excerpt") and any(d.get("url")==doc["url"] and d.get("excerpt") for d in latest_docs):
                    doc["method"]=3
            persist_source(out_dir,tk,as_of,independent if (comparison_source or "").startswith("NASDAQ") else None,evidence)
            doc_period = max((r.get("period") or "" for r in evidence),default="")
            financial_period = stmt.get("period_end_date")
            lag = bool(doc_period and financial_period and (date.fromisoformat(doc_period)-date.fromisoformat(financial_period)).days>7)
            stocks_payload[tk]["row"].update(financial_hold=pending or lag,latest_filing_period=doc_period)
            stocks_payload[tk]["res"]["filing_source"] = "SEC_LIVE" if latest_docs else "SEC_ARCHIVED"
            res_full["financial_comparison"] = {"model_period":financial_period,"filing_period":doc_period,"model_update_pending":lag}
            watch=filing_watch(evidence)
            note=issuer_note(tk,evidence,as_of)
            stock["res"].update(watch=watch,issuer_note=note,challenge=challenge(stock["row"],annual))
            release=evidence[0].get("release") if evidence else None
            if release:
                evidence=[*evidence,release]
            res_full["filing_evidence"] = evidence
            res_full["counter_checks"]=stock["res"]["challenge"]
            res_full["issuer_note"]=note
            if lag:
                stocks_payload[tk]["row"].update(gate="DATA_PENDING",action="HOLD_MONITOR",quad="DATA_PENDING")
            res_full["numerical_evidence"]={k:stmt.get(k) for k in ("revenue","net_income","cfo","capex","stock_based_comp","period_end_date","filing_date")}
            res_full["valuation_context"]={"ranking_incomplete":not audit.get("ranking_ready"),"reference":reference,"data_hold":pending or lag or hold,"price":row["price"],"price_date":as_of}
            sig = hashlib.sha256(json.dumps(["research-v5",os.getenv("STOCK_AI_PROVIDER","gemini"),os.getenv("GEMINI_MODEL"),
                as_of, tk, v.get("gate_status"),v.get("iv_base"),res_full["numerical_evidence"], evidence,
                res_full["valuation_context"]["data_hold"],res_full["valuation_context"]["ranking_incomplete"]],
                sort_keys=True,default=str).encode()).hexdigest()
            cache_file = out_dir/"history"/"research"/(tk+".json")
            cached = json.loads(cache_file.read_text()) if cache_file.exists() else {}
            if not any(d.get("excerpt") for d in evidence):
                stocks_payload[tk]["res"].update(memo_status="EVIDENCE_PENDING",filings=evidence)
                continue
            if cached.get("signature")==sig and cached["memo"].get("status")=="LIVE_RESPONSE":
                memo = cached["memo"]
            else:
                memo = generate_stock_ai_memo(dd["security"], v, m, dd["resonance"], res_full)
                if memo.get("status")=="LIVE_RESPONSE" and memo.get("verified_quotes"):
                    cache_file.parent.mkdir(parents=True,exist_ok=True)
                    cache_file.write_text(json.dumps(dict(signature=sig,memo=memo),ensure_ascii=False))
            stocks_payload[tk]["res"].update(memo=memo["memo_markdown"],memo_source=memo["ai_source"],
                    memo_attempts=memo.get("attempts"),memo_at=memo.get("generated_at"),memo_status=memo.get("status"),usage=memo.get("usage"),verified_quotes=memo.get("verified_quotes",[]),filings=evidence)

    if not stocks_payload:
        raise RuntimeError("No eligible stocks to publish")

    if live_network:
        audit=scan_res["full_market_audit"]
        audit["research_coverage"] = {
            "targets": sorted(targets), "dossiers":len(stocks_payload),
            "filing_checks":sum(bool(x["res"].get("watch")) for x in stocks_payload.values()),
            "with_citations":sum(bool(x["res"].get("verified_quotes")) for x in stocks_payload.values()),
            "unverified":sum(x["res"].get("mr")=="UNVERIFIED" for x in stocks_payload.values())}
        audit["entry_ready"]=bool(audit.get("entry_ready") and scan_res["regime"].get("new_entries_allowed")
                                  and scan_res["regime"].get("source")=="YAHOO_FINANCE_LIVE")
        for stock in stocks_payload.values():
            r=stock["row"]
            if not audit["entry_ready"] or r["quote_hold"] or r["financial_hold"] or r.get("supplement"):
                if r["quad"] in {"PRIME_RESONANCE","VALUE_BUY_ZONE","MOMENTUM_VCP_READY"}:
                    r["research_quad"]=r["quad"]
                    r["quad"]="RESEARCH_ONLY"
                r["research_action"]=r["action"]
                if r["action"] in ("STRONG_BUY","ACTIONABLE_BUY"):
                    r["action"]="HOLD_MONITOR"
        sys_ports, bt = publish_observations(out_dir,scan_res,stocks_payload,statements,marks,macro_overview)
        from app.market_ledger import publish_health
        publish_health(out_dir,scan_res,stocks_payload)
        scan_res["full_market_audit"].pop("decisions",None)
        for run in scanner_status.get("recent_runs",[]):
            run.get("regime_snapshot",{}).pop("full_market_audit",None)
    meta_payload = {
        "scan_funnel": scan_res["funnel"],
        "as_of_date": as_of,
        "overview": overview,
        "presets": presets,
        "f_labels": [
            ["F1", "ROA > 0"], ["F2", "CFO > 0"], ["F3", "ROA 改善"], ["F4", "CFO > 淨利"],
            ["F5", "槓桿下降"], ["F6", "流動比改善"], ["F7", "無稀釋增發"], ["F8", "毛利率提升"], ["F9", "資產週轉提升"],
        ],
        "st2_keys": st2_keys,
        "portfolio": portfolio,
        "backtest": {
            "strategies": bt,
            "matrices": compute_expectancy_matrices(),
            "mc": run_markov_monte_carlo(n_paths=400, n_trades=120),
        },
        "scanner_status": scanner_status,
        "risk_dashboard": risk_dash,
        "system_portfolios": sys_ports,
        "full_market_audit": scan_res.get("full_market_audit") or {},
        "macro_overview": macro_overview,
        "macro_brief": macro_brief,
    }

    static_dir = BACKEND_DIR / "app" / "static"
    out_dir.mkdir(parents=True, exist_ok=True)
    if static_dir.resolve() != out_dir.resolve():
        shutil.copytree(static_dir/"research",out_dir/"research",dirs_exist_ok=True)
    for asset in ("funds.html","providers.html", "manifest.json", "icon.svg", "apple-touch-icon.png", "icon-192.png", "icon-512.png", "sw.js"):
        shutil.copy2(static_dir / asset, out_dir / asset)
    (out_dir / ".nojekyll").write_text("", encoding="utf-8")

    # Same public snapshot as the static app. The authenticated client only
    # imports data from Pages, never executable third-party HTML or scripts.
    snapshot = json.dumps({"meta": meta_payload, "stocks": stocks_payload},
                          ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    (out_dir / "jarvis-data.json.gz").write_bytes(
        gzip.compress(snapshot.encode("utf-8"), compresslevel=6, mtime=0)
    )
    # Two fixed cross-user assets. Never send a portfolio or a ticker to the CDN.
    chart_version=hashlib.sha256(snapshot.encode()).hexdigest()
    chart_keys={"bars","barDates","waves"}
    main_rows={t:{k:v for k,v in row.items() if k not in chart_keys} for t,row in stocks_payload.items()}
    charts={t:{k:row[k] for k in chart_keys if k in row} for t,row in stocks_payload.items()}
    for name, payload in [("main",dict(meta=dict(meta_payload,chart_version=chart_version),stocks=main_rows)),
                          ("charts",dict(version=chart_version,charts=charts))]:
        (out_dir/f"jarvis-{name}.json.gz").write_bytes(gzip.compress(
            json.dumps(payload,ensure_ascii=False,allow_nan=False,separators=(",",":")).encode(),compresslevel=6,mtime=0))
    template_lines = (static_dir / "index.html").read_text(encoding="utf-8").splitlines(True)
    idx_meta = next(i for i, l in enumerate(template_lines) if "window.__META__ =" in l)
    idx_stocks = next(i for i, l in enumerate(template_lines) if "window.__STOCKS__ =" in l)
    template_lines[idx_meta] = "    window.__META__ = " + json.dumps(meta_payload, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/") + ";\n"
    template_lines[idx_stocks] = "    window.__STOCKS__ = " + json.dumps(stocks_payload, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/") + ";\n"
    (out_dir / "index.html").write_text("".join(template_lines), encoding="utf-8")
    print(f"Built PWA bundle in {out_dir}: {len(stocks_payload)} stocks, audit={meta_payload['full_market_audit'].get('tickers_actually_evaluated')}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--out-dir", type=Path, default=BACKEND_DIR / "app" / "static")
    parser.add_argument("--offline", action="store_true")
    parser.add_argument("--batch-limit", type=int, default=24)
    args = parser.parse_args()
    build_pages_bundle(args.out_dir, live_network=not args.offline, batch_limit=args.batch_limit)
