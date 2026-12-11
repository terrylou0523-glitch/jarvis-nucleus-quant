from __future__ import annotations

import math
import time
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from typing import Any

import pandas as pd
import yfinance as yf

_MACRO_CACHE: dict[str, Any] = {"ts": 0.0, "data": None}

US_INDICES = [
    ("SPY", "標普 500", "US Equity"),
    ("QQQ", "納斯達克 100", "Tech / Growth"),
    ("IWM", "羅素 2000 小盤", "Small Cap"),
    ("DIA", "道瓊工業", "Blue Chip"),
    ("^VIX", "VIX 恐慌指數", "Volatility"),
]

GLOBAL_MACRO_ASSETS = [
    ("^TNX", "美國 10Y 債息", "利率", "%"),
    ("^IRX", "美國 3M 國庫券", "短息", "%"),
    ("DX-Y.NYB", "美元指數 DXY", "匯率", ""),
    ("GC=F", "黃金期貨", "避險", "$"),
    ("CL=F", "WTI 原油", "能源", "$"),
    ("HG=F", "銅期貨 (景氣)", "工業", "$"),
    ("TLT", "20Y 長債 ETF", "債市", "$"),
    ("HYG", "高收益信用債", "信用", "$"),
    ("^HSI", "香港恆生指數", "亞太", ""),
    ("^N225", "日經 225 指數", "亞太", ""),
    ("EEM", "新興市場 ETF", "全球", "$"),
    ("BTC-USD", "比特幣流動性", "風險", "$"),
]

SECTOR_ETFS = [
    ("XLK", "科技"),
    ("XLF", "金融"),
    ("XLV", "醫療"),
    ("XLY", "非必需消費"),
    ("XLP", "必需消費"),
    ("XLI", "工業"),
    ("XLE", "能源"),
    ("XLB", "原材料"),
    ("XLRE", "不動產"),
    ("XLU", "公用事業"),
    ("XLC", "通訊服務"),
]


def _extract_sub(panel: pd.DataFrame, sym: str) -> pd.DataFrame:
    if panel is None or panel.empty:
        return pd.DataFrame()
    if isinstance(panel.columns, pd.MultiIndex):
        lvl0 = panel.columns.get_level_values(0)
        if sym in lvl0:
            sub = panel[sym].copy()
            return sub.dropna(subset=["Close"]) if "Close" in sub.columns else sub
        lvl1 = panel.columns.get_level_values(1)
        if sym in lvl1:
            sub = panel.xs(sym, axis=1, level=1).copy()
            return sub.dropna(subset=["Close"]) if "Close" in sub.columns else sub
        return pd.DataFrame()
    return panel.dropna(subset=["Close"]).copy() if "Close" in panel.columns else pd.DataFrame()


def _calc_asset_stats(df: pd.DataFrame, sym: str, label: str, group: str, unit: str = "$") -> dict[str, Any] | None:
    if df is None or len(df) < 2:
        return None
    closes = df["Close"].dropna().astype(float)
    if len(closes) < 2:
        return None
    px = float(closes.iloc[-1])
    prev = float(closes.iloc[-2])
    chg_1d = ((px / prev) - 1.0) * 100.0 if prev != 0 else 0.0
    c_1m = float(closes.iloc[-22]) if len(closes) >= 22 else float(closes.iloc[0])
    chg_1m = ((px / c_1m) - 1.0) * 100.0 if c_1m != 0 else 0.0
    sma50 = float(closes.rolling(min(50, len(closes))).mean().iloc[-1])
    sma200 = float(closes.rolling(min(200, len(closes))).mean().iloc[-1])
    above_50 = px > sma50
    above_200 = px > sma200

    dist_20d = 0
    if sym == "SPY" and "Volume" in df.columns and len(df) >= 21:
        rets = df["Close"].pct_change()
        vol_up = df["Volume"] > df["Volume"].shift(1)
        dist_20d = int(((rets <= -0.002) & vol_up).iloc[-20:].sum())

    return {
        "symbol": sym,
        "label": label,
        "group": group,
        "unit": unit,
        "price": round(px, 2),
        "chg_1d_pct": round(chg_1d, 2),
        "chg_1m_pct": round(chg_1m, 2),
        "sma50": round(sma50, 2),
        "sma200": round(sma200, 2),
        "above_50sma": bool(above_50),
        "above_200sma": bool(above_200),
        "dist_days_20d": dist_20d if sym == "SPY" else None,
    }


def _classify_news_headline(title: str, source: str, published: str, link: str = "") -> dict[str, Any]:
    """Classify a real global/market headline into topic, impact direction, severity, and Cantonese market impact."""
    low = title.lower()

    # Topic & affected sectors
    if any(k in low for k in ("fed", "powell", "rate hike", "rate cut", "fomc", "treasury", "yield", "cpi", "inflation", "pce", "payroll", "jobs", "gdp", "recession")):
        topic = "央行利率與通脹"
        sectors = ["TLT 美債", "XLF 金融", "XLK 科技估值"]
    elif any(k in low for k in ("tariff", "trade war", "china", "geopolit", "sanction", "war", "iran", "middle east", "export", "trump")):
        topic = "地緣政治與關稅"
        sectors = ["XLI 工業", "XLK 半導體", "GC=F 黃金"]
    elif any(k in low for k in ("oil", "opec", "crude", "energy", "gold", "copper", "commodity")):
        topic = "能源與大宗商品"
        sectors = ["XLE 能源", "XLB 原材料", "XLI 工業"]
    elif any(k in low for k in ("ai ", "ai,", "nvda", "nvidia", "chip", "semiconductor", "openai", "data center", "tech", "nasdaq", "cloud", "apple", "microsoft")):
        topic = "AI 與科技資本開支"
        sectors = ["XLK 科技", "XLC 通訊", "XLU 電力基建"]
    elif any(k in low for k in ("bank", "credit", "default", "debt", "funding", "private credit", "bond", "liquidity")):
        topic = "流動性與信用風險"
        sectors = ["HYG 高收益債", "XLF 銀行", "IWM 小盤股"]
    else:
        topic = "大市焦點與財報"
        sectors = ["SPY 標普大盤", "QQQ 成長股"]

    bear_kw = (
        "dip", "drop", "fall", "plunge", "slide", "slump", "selloff", "sell-off", "tumble", "sink",
        "risk", "fear", "warn", "hawkish", "rate hike", "more rate", "inflation hot", "surge in yield",
        "tariff", "sanction", "recession", "slowdown", "layoff", "cut outlook", "miss", "downgrade",
        "conflict", "war", "crisis", "pressure", "bubble", "funding concern", "volatility", "vix",
    )
    bull_kw = (
        "rally", "surge", "jump", "soar", "gain", "rise", "rebound", "record high", "beat", "upgrade",
        "rate cut", "dovish", "cooling inflation", "soft landing", "strong demand", "boom", "breakout",
        "stimulus", "deal", "truce", "easing", "buyback", "guidance raise", "outperform",
    )

    b_hits = sum(1 for k in bear_kw if k in low)
    g_hits = sum(1 for k in bull_kw if k in low)

    if b_hits > g_hits:
        direction = "BEARISH"
        dir_zh = "利空承壓"
        severity = "HIGH" if b_hits >= 2 or topic in ("央行利率與通脹", "地緣政治與關稅", "流動性與信用風險") else "MEDIUM"
    elif g_hits > b_hits:
        direction = "BULLISH"
        dir_zh = "利好偏多"
        severity = "HIGH" if g_hits >= 2 or topic in ("央行利率與通脹", "AI 與科技資本開支") else "MEDIUM"
    else:
        direction = "NEUTRAL"
        dir_zh = "中性觀望"
        severity = "MEDIUM"

    # Build grounded Traditional Chinese impact note
    if direction == "BEARISH":
        if topic == "央行利率與通脹":
            impact_zh = "利率維持高檔或再加息預期升溫，直接壓縮成長股估值倍數並抬高折現率（Hurdle Rate），建議嚴守停損與總倉位上限。"
        elif topic == "AI 與科技資本開支":
            impact_zh = "AI 融資或資本開支回報引發市場疑慮，高估值科技領漲股易出現波動回吐，切忌在整理未完成前追價。"
        elif topic == "地緣政治與關稅":
            impact_zh = "關稅或地緣摩擦抬升供應鏈與通脹不確定性，資金短線傾向轉往黃金、防禦性公用事業及高現金流本土企業。"
        elif topic == "流動性與信用風險":
            impact_zh = "信用與融資收緊警訊通常領先股市回撤，需密切留意 HYG 高收益債與小盤股 IWM 是否同步破底。"
        else:
            impact_zh = "消息面偏空壓抑短線風險偏好，若大盤跌破關鍵均線宜啟動 SHIELD 減倉降熱度。"
    elif direction == "BULLISH":
        if topic == "央行利率與通脹":
            impact_zh = "通脹降溫或鴿派訊號有助壓低 10 年期美債殖利率，為科技成長股與高 ROIC 資產提供估值擴張順風。"
        elif topic == "AI 與科技資本開支":
            impact_zh = "AI 算力與基礎設施需求持續獲業績驗證，強化半導體、雲端與電力設備板塊主升浪動能。"
        else:
            impact_zh = "正面催化提振市場風險胃納，配合大市站穩 50SMA 時可依漸進式風控階梯放大雙引擎共振倉位。"
    else:
        impact_zh = "事件偏向結構性輪動或待數據確認，建議觀察美債息與板塊資金流向再作倉位調整。"

    return {
        "title": title.strip(),
        "source": source,
        "published": published,
        "link": link,
        "topic": topic,
        "direction": direction,
        "direction_zh": dir_zh,
        "severity": severity,
        "affected_sectors": sectors,
        "impact_zh": impact_zh,
    }


def fetch_live_macro_news(live_network: bool = True, limit: int = 12) -> list[dict[str, Any]]:
    """Fetch real live global macro & US market news from Yahoo Finance and CNBC RSS feeds."""
    if not live_network:
        return [
            _classify_news_headline(
                "Fed signals data-dependent rate path as Treasury yields test key resistance",
                "Macro Baseline",
                datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
            ),
            _classify_news_headline(
                "AI infrastructure funding and data center power demand remain in institutional focus",
                "Market Baseline",
                datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
            ),
        ]

    raw_items: list[tuple[str, str, str, str]] = []
    seen_titles: set[str] = set()

    # 1. Yahoo Finance live news on SPY & ^TNX
    for sym in ("SPY", "QQQ"):
        try:
            items = yf.Ticker(sym).news or []
            for it in items[:6]:
                c = it.get("content") if isinstance(it, dict) and isinstance(it.get("content"), dict) else it
                title = str(c.get("title") or "").strip()
                if not title or title.lower() in seen_titles:
                    continue
                seen_titles.add(title.lower())
                prov = (c.get("provider") or {}).get("displayName") if isinstance(c.get("provider"), dict) else "Yahoo Finance"
                pub = str(c.get("pubDate") or "")[:16].replace("T", " ")
                url = (c.get("canonicalUrl") or {}).get("url", "") if isinstance(c.get("canonicalUrl"), dict) else ""
                raw_items.append((title, prov or "Yahoo Finance", pub or "LIVE", url))
        except Exception:
            pass

    # 2. CNBC Top Market & Economy RSS feeds
    for src_name, rss_url in (
        ("CNBC Economy", "https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=20910258"),
        ("CNBC Top News", "https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=100003114"),
    ):
        try:
            req = urllib.request.Request(rss_url, headers={"User-Agent": "Mozilla/5.0 QuantDualEngine/2.0"})
            with urllib.request.urlopen(req, timeout=6) as resp:
                xml_bytes = resp.read()
            root = ET.fromstring(xml_bytes)
            for item in root.findall(".//item")[:6]:
                title = (item.findtext("title") or "").strip()
                if not title or title.lower() in seen_titles:
                    continue
                seen_titles.add(title.lower())
                pub = (item.findtext("pubDate") or "").strip()[:22]
                link = (item.findtext("link") or "").strip()
                raw_items.append((title, src_name, pub or "LIVE", link))
        except Exception:
            pass

    classified = [_classify_news_headline(t, s, p, l) for (t, s, p, l) in raw_items[:limit]]
    if not classified:
        return fetch_live_macro_news(live_network=False)
    return classified


def fetch_global_macro_overview(
    live_network: bool = True,
    breadth_override: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """
    Fetch complete US Market Internals, 11-Sector Rotation, Global Macro indicators,
    and Live News Impact Analysis. Cached 10 minutes when live.
    """
    now_ts = time.time()
    if live_network and _MACRO_CACHE["data"] is not None and (now_ts - float(_MACRO_CACHE["ts"])) < 600.0:
        cached = dict(_MACRO_CACHE["data"])
        if breadth_override:
            cached["full_market_breadth"] = breadth_override
        return cached

    indices_out: list[dict[str, Any]] = []
    macro_out: list[dict[str, Any]] = []
    sectors_out: list[dict[str, Any]] = []

    if live_network:
        # Split into 2 clean batches so individual Yahoo timeouts don't stall everything
        idx_macro_syms = [s for s, _, _ in US_INDICES] + [s for s, _, _, _ in GLOBAL_MACRO_ASSETS]
        sec_syms = [s for s, _ in SECTOR_ETFS]
        try:
            dl1 = yf.download(idx_macro_syms, period="1y", auto_adjust=False, group_by="ticker", progress=False, threads=True)
            for sym, lbl, grp in US_INDICES:
                st = _calc_asset_stats(_extract_sub(dl1, sym), sym, lbl, grp, "" if sym.startswith("^") else "$")
                if st:
                    indices_out.append(st)
            for sym, lbl, grp, unit in GLOBAL_MACRO_ASSETS:
                st = _calc_asset_stats(_extract_sub(dl1, sym), sym, lbl, grp, unit)
                if st:
                    macro_out.append(st)
        except Exception:
            pass

        try:
            dl2 = yf.download(sec_syms, period="3mo", auto_adjust=False, group_by="ticker", progress=False, threads=True)
            for sym, lbl in SECTOR_ETFS:
                st = _calc_asset_stats(_extract_sub(dl2, sym), sym, lbl, "Sector", "$")
                if st:
                    sectors_out.append(st)
        except Exception:
            pass

    baseline_indices = not indices_out
    baseline_macro = not macro_out
    if not indices_out:
        indices_out = [
            {"symbol": "SPY", "label": "標普 500", "group": "US Equity", "unit": "$", "price": 598.4, "chg_1d_pct": -0.4, "chg_1m_pct": 1.2, "sma50": 584.2, "sma200": 552.8, "above_50sma": True, "above_200sma": True, "dist_days_20d": 2},
            {"symbol": "QQQ", "label": "納斯達克 100", "group": "Tech / Growth", "unit": "$", "price": 514.6, "chg_1d_pct": -0.6, "chg_1m_pct": 1.8, "sma50": 502.1, "sma200": 470.5, "above_50sma": True, "above_200sma": True, "dist_days_20d": None},
            {"symbol": "IWM", "label": "羅素 2000 小盤", "group": "Small Cap", "unit": "$", "price": 236.5, "chg_1d_pct": -0.9, "chg_1m_pct": -1.4, "sma50": 238.0, "sma200": 225.0, "above_50sma": False, "above_200sma": True, "dist_days_20d": None},
            {"symbol": "^VIX", "label": "VIX 恐慌指數", "group": "Volatility", "unit": "", "price": 16.4, "chg_1d_pct": 3.1, "chg_1m_pct": 4.2, "sma50": 15.8, "sma200": 16.0, "above_50sma": True, "above_200sma": True, "dist_days_20d": None},
        ]
    if not macro_out:
        macro_out = [
            {"symbol": "^TNX", "label": "美國 10Y 債息", "group": "利率", "unit": "%", "price": 4.25, "chg_1d_pct": 0.5, "chg_1m_pct": 1.2, "sma50": 4.2, "sma200": 4.1, "above_50sma": True, "above_200sma": True},
            {"symbol": "^IRX", "label": "美國 3M 國庫券", "group": "短息", "unit": "%", "price": 4.35, "chg_1d_pct": 0.0, "chg_1m_pct": -0.5, "sma50": 4.4, "sma200": 4.6, "above_50sma": False, "above_200sma": False},
            {"symbol": "DX-Y.NYB", "label": "美元指數 DXY", "group": "匯率", "unit": "", "price": 104.2, "chg_1d_pct": 0.2, "chg_1m_pct": 0.8, "sma50": 103.5, "sma200": 103.0, "above_50sma": True, "above_200sma": True},
            {"symbol": "GC=F", "label": "黃金期貨", "group": "避險", "unit": "$", "price": 2650.0, "chg_1d_pct": 0.6, "chg_1m_pct": 3.5, "sma50": 2580.0, "sma200": 2400.0, "above_50sma": True, "above_200sma": True},
            {"symbol": "CL=F", "label": "WTI 原油", "group": "能源", "unit": "$", "price": 71.2, "chg_1d_pct": -0.8, "chg_1m_pct": -2.1, "sma50": 72.5, "sma200": 75.0, "above_50sma": False, "above_200sma": False},
        ]

    sectors_out.sort(key=lambda x: x.get("chg_1m_pct", 0.0), reverse=True)
    news_items = fetch_live_macro_news(live_network=live_network, limit=12)

    # Synthesize Macro Tailwind Score (0 - 100) & Yield Curve / News Sentiment
    idx_map = {x["symbol"]: x for x in indices_out}
    mac_map = {x["symbol"]: x for x in macro_out}
    spy = idx_map.get("SPY", {})
    vix = idx_map.get("^VIX", {})
    tnx = mac_map.get("^TNX", {})
    irx = mac_map.get("^IRX", {})
    hyg = mac_map.get("HYG", {})
    dxy = mac_map.get("DX-Y.NYB", {})

    yield_10y = float(tnx.get("price") or 4.25)
    yield_3m = float(irx.get("price") or 4.35)
    curve_spread_bps = round((yield_10y - yield_3m) * 100.0, 1)
    curve_status = "正常陡峭 (Normal)" if curve_spread_bps >= 15 else ("倒掛警戒 (Inverted)" if curve_spread_bps < 0 else "平坦觀望 (Flat)")

    score = 50
    if spy.get("above_200sma"):
        score += 14
    else:
        score -= 16
    if spy.get("above_50sma"):
        score += 10
    else:
        score -= 10
    vix_px = float(vix.get("price") or 18.0)
    if vix_px < 18:
        score += 12
    elif vix_px >= 25:
        score -= 15
    elif vix_px >= 22:
        score -= 8
    if yield_10y >= 4.6:
        score -= 10
    elif yield_10y <= 4.1:
        score += 6
    if hyg and hyg.get("above_50sma"):
        score += 6
    elif hyg:
        score -= 6
    if dxy and float(dxy.get("chg_1m_pct") or 0) > 2.5:
        score -= 5

    breadth = breadth_override or {}
    pct_200 = breadth.get("pct_above_200sma")
    if pct_200 is not None:
        if pct_200 >= 60:
            score += 10
        elif pct_200 < 35:
            score -= 12

    bull_news = sum(1 for n in news_items if n["direction"] == "BULLISH")
    bear_news = sum(1 for n in news_items if n["direction"] == "BEARISH")
    if bear_news > bull_news + 1:
        score -= 6
        news_tone = "偏空防禦 (RISK-OFF)"
    elif bull_news > bear_news + 1:
        score += 6
        news_tone = "偏多順風 (RISK-ON)"
    else:
        news_tone = "多空分歧 (MIXED)"

    score = max(5, min(95, int(round(score))))
    if score >= 65:
        macro_verdict = "全球宏觀順風 · 可維持積極多頭配置"
        macro_action = "美股指數與流動性指標健康，優先部署雙引擎共振與 Stage 2 突破領漲股，風險配額維持 1.0x。"
    elif score >= 42:
        macro_verdict = "宏觀震盪拉鋸 · 精選高護城河並減半倉位"
        macro_action = "利率或波動率干擾增加，建議總曝險控制在 55% 以內，以高 ROIC 折價價值股搭配緊湊止損。"
    else:
        macro_verdict = "宏觀逆風防禦 · 啟動資本保全與現金優先"
        macro_action = "大市跌破關鍵均線、寬度轉弱或利率／VIX 承壓，嚴格執行 SHIELD 20% 防守上限，切勿逆勢重倉追高。"

    res = {
        "updated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "source": ("PARTIAL_BASELINE" if baseline_indices or baseline_macro else "YAHOO_FINANCE_AND_CNBC_LIVE") if live_network else "OFFLINE_BASELINE",
        "baseline_indices": baseline_indices,
        "baseline_macro": baseline_macro,
        "macro_tailwind_score": score,
        "macro_verdict": macro_verdict,
        "macro_action": macro_action,
        "yield_curve": {
            "us_10y_pct": round(yield_10y, 2),
            "us_3m_pct": round(yield_3m, 2),
            "spread_bps": curve_spread_bps,
            "status": curve_status,
        },
        "indices": indices_out,
        "global_macro": macro_out,
        "sector_rotation": sectors_out,
        "full_market_breadth": breadth,
        "news_summary": {
            "total": len(news_items),
            "bullish_count": bull_news,
            "bearish_count": bear_news,
            "neutral_count": len(news_items) - bull_news - bear_news,
            "sentiment_label": news_tone,
        },
        "news": news_items,
    }
    if live_network:
        _MACRO_CACHE["ts"] = now_ts
        _MACRO_CACHE["data"] = dict(res)
    return res
