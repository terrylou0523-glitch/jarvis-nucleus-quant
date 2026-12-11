# Antigravity 量化價值選股 App 開發規格書（System Prompt + Database Schema）

> 使用方法：將本檔案直接放入 Antigravity 專案根目錄（例如命名為 `SPEC.md`），或直接複製「第一部分：Master System Prompt」配合其餘章節貼入 Antigravity，即可引導其一次建構具備實證量化邏輯的選股、估值與出貨監控系統。

---

## 第一部分：Antigravity Master System Prompt

```text
You are a senior quantitative financial engineer and full-stack architect.
Build a production-grade Value Investing Stock Screener, Valuation Calculator, and Portfolio Exit-Alert Web App based strictly on the empirical specification in this document.

### Core Product Objective
Implement a 5-stage quantitative value investing pipeline:
1. Point-in-Time (PIT) Data Ingestion with strict anti-look-ahead bias protection.
2. Forensic & Bankruptcy Hard Gate (Beneish M-Score, Altman Z-Score, Sloan Accruals).
3. Dual-Axis Composite Scoring Engine (Enterprise Valuation + Quality/ROIC + Piotroski F-Score + Capital Discipline) with 5 switchable empirical strategy presets.
4. Triangulated Buy-Price Range Engine (Conservative Owner-Earnings DCF + Reverse DCF Binary Search Solver + Normalized Multiple Band) with Dynamic Margin of Safety (MoS) and Momentum Timing Gate.
5. Automated Portfolio Exit State Machine (EXIT-01 to EXIT-05) designed to eliminate behavioral selling drag.

### Non-Negotiable Quantitative Engineering Rules
1. ZERO Look-Ahead Bias: Never join financial statements by `period_end_date` for historical screening or backtesting. Always filter by `available_date <= as_of_date`, where `available_date = COALESCE(filing_date, period_end_date + INTERVAL '90 days')`.
2. ZERO Survivorship Bias (Backtest Mode): Include delisted tickers (`is_active = FALSE`) up to their `delisted_date`.
3. Mandatory Sector Routing: Automatically route `Financials`, `Real Estate`, and `Utilities` away from EV/EBIT and Altman Z-Score pipelines into dedicated sector models (Banks: P/B vs ROE; REITs: P/FFO; Utilities: EV/EBITDA + Dividend Coverage).
4. Liquidity Floor: Default screen excludes stocks with `market_cap < $200M USD` (or equivalent) or `avg_daily_vol_30d_usd < $1M USD` (user-configurable).
5. No Naive Tight Stop-Losses: Do not implement fixed 8%-10% trailing stop-losses for deep value portfolios; use fundamental deterioration (`EXIT-01`) and valuation overshoot (`EXIT-02`) rules instead.

### Recommended Tech Stack (Adapt if project already initialized)
- Frontend: Next.js (App Router, TypeScript, Tailwind CSS, Recharts)
- Backend / Quant Engine: Python (FastAPI, Pandas, NumPy) or TypeScript API routes
- Database: PostgreSQL (or SQLite for local MVP) using the exact DDL in Part 2
- Data Provider Abstraction: Pluggable adapter interface (`MarketDataProvider`) supporting Financial Modeling Prep (FMP), EODHD, Polygon.io, or local CSV/seed data for offline testing.
```

---

## 第二部分：資料庫架構（PostgreSQL / SQLite DDL）

```sql
-- 1. 證券主檔（支援退市股以消除倖存者偏差）
CREATE TABLE securities (
    ticker              VARCHAR(20) PRIMARY KEY,
    company_name        VARCHAR(200) NOT NULL,
    exchange            VARCHAR(32) NOT NULL,
    currency            VARCHAR(8) NOT NULL DEFAULT 'USD',
    gics_sector         VARCHAR(64) NOT NULL,
    gics_industry       VARCHAR(100),
    is_cyclical         BOOLEAN NOT NULL DEFAULT FALSE,
    is_active           BOOLEAN NOT NULL DEFAULT TRUE,
    delisted_date       DATE,
    updated_at          TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- 2. 時點財務報表（Point-in-Time Financials，強制記錄公開日期防前視偏差）
CREATE TABLE financial_statements_pit (
    id                      BIGSERIAL PRIMARY KEY,
    ticker                  VARCHAR(20) NOT NULL REFERENCES securities(ticker),
    period_type             VARCHAR(8) NOT NULL CHECK (period_type IN ('FY', 'Q1', 'Q2', 'Q3', 'Q4', 'TTM')),
    period_end_date         DATE NOT NULL,
    filing_date             DATE,
    available_date          DATE NOT NULL, -- COALESCE(filing_date, period_end_date + 90 days)

    -- Income Statement
    revenue                 NUMERIC(20, 2),
    cost_of_revenue         NUMERIC(20, 2),
    gross_profit            NUMERIC(20, 2),
    sga_expense             NUMERIC(20, 2),
    depreciation_amort      NUMERIC(20, 2),
    ebit                    NUMERIC(20, 2),
    ebitda                  NUMERIC(20, 2),
    interest_expense        NUMERIC(20, 2),
    tax_expense             NUMERIC(20, 2),
    pretax_income           NUMERIC(20, 2),
    net_income              NUMERIC(20, 2),

    -- Cash Flow Statement
    cfo                     NUMERIC(20, 2), -- Operating Cash Flow
    capex                   NUMERIC(20, 2), -- Stored as positive cash outflow
    stock_based_comp        NUMERIC(20, 2),
    dividends_paid          NUMERIC(20, 2), -- Positive outflow
    share_repurchases       NUMERIC(20, 2), -- Net buybacks (positive = buyback, negative = issuance)
    ffo                     NUMERIC(20, 2), -- For REITs only

    -- Balance Sheet
    cash_and_equiv          NUMERIC(20, 2),
    accounts_receivable     NUMERIC(20, 2),
    current_assets          NUMERIC(20, 2),
    ppe_net                 NUMERIC(20, 2),
    total_assets            NUMERIC(20, 2),
    current_liabilities     NUMERIC(20, 2),
    short_term_debt         NUMERIC(20, 2),
    long_term_debt          NUMERIC(20, 2),
    total_debt              NUMERIC(20, 2),
    total_liabilities       NUMERIC(20, 2),
    retained_earnings       NUMERIC(20, 2),
    preferred_stock         NUMERIC(20, 2) DEFAULT 0,
    minority_interest       NUMERIC(20, 2) DEFAULT 0,
    shareholders_equity     NUMERIC(20, 2),
    tangible_book_value     NUMERIC(20, 2),
    shares_diluted          NUMERIC(20, 2),

    UNIQUE (ticker, period_type, period_end_date)
);

CREATE INDEX idx_fin_pit_lookup ON financial_statements_pit (ticker, period_type, available_date DESC);

-- 3. 每日行情與動能數據
CREATE TABLE daily_market_data (
    ticker                  VARCHAR(20) NOT NULL REFERENCES securities(ticker),
    trade_date              DATE NOT NULL,
    close_price             NUMERIC(14, 4) NOT NULL,
    adj_close               NUMERIC(14, 4) NOT NULL,
    volume                  BIGINT,
    market_cap              NUMERIC(20, 2),
    avg_daily_vol_30d_usd   NUMERIC(20, 2),
    sma_200                 NUMERIC(14, 4),
    momentum_6m             NUMERIC(10, 6), -- (adj_close_t / adj_close_t-126d) - 1
    momentum_6m_pct_rank    NUMERIC(6, 2),  -- 0 to 100 cross-sectional percentile
    beta_2y                 NUMERIC(8, 4),
    PRIMARY KEY (ticker, trade_date)
);

-- 4. 量化評分與估值快照（每日或每週批次運算結果）
CREATE TABLE valuation_and_scores (
    ticker                  VARCHAR(20) NOT NULL REFERENCES securities(ticker),
    as_of_date              DATE NOT NULL,
    gate_status             VARCHAR(24) NOT NULL CHECK (gate_status IN ('PASS', 'REJECTED_TRAP', 'EXCLUDED_LIQUIDITY', 'SECTOR_ROUTED')),
    gate_flags_json         TEXT,           -- JSON array of triggered warning reasons

    -- Forensic Metrics
    beneish_m_score         NUMERIC(10, 4),
    altman_z_score          NUMERIC(10, 4),
    sloan_accruals          NUMERIC(10, 4),

    -- Valuation & Quality Factors
    enterprise_value        NUMERIC(20, 2),
    ev_ebit                 NUMERIC(12, 4),
    ev_ebitda               NUMERIC(12, 4),
    fcf_ev                  NUMERIC(10, 4),
    shareholder_yield       NUMERIC(10, 4),
    roic_5y_median          NUMERIC(10, 4),
    wacc_est                NUMERIC(10, 4),
    gp_to_assets            NUMERIC(10, 4),
    piotroski_f_score       SMALLINT CHECK (piotroski_f_score BETWEEN 0 AND 9),
    net_debt_to_ebitda      NUMERIC(10, 4),
    interest_coverage       NUMERIC(10, 4),
    asset_growth_yoy        NUMERIC(10, 4),

    -- Composite Scores (0 - 100)
    val_score               NUMERIC(6, 2),
    qual_score              NUMERIC(6, 2),
    safety_score            NUMERIC(6, 2),
    total_score             NUMERIC(6, 2),

    -- Triangulated Valuation & Buy Zone
    iv_dcf                  NUMERIC(14, 4),
    iv_multiple             NUMERIC(14, 4),
    iv_fcf                  NUMERIC(14, 4),
    iv_base                 NUMERIC(14, 4),
    reverse_dcf_implied_g   NUMERIC(10, 4),
    mos_required            NUMERIC(6, 4),  -- e.g. 0.25, 0.35, 0.45
    buy_ceiling_price       NUMERIC(14, 4),
    strong_buy_price        NUMERIC(14, 4),
    price_to_iv_ratio       NUMERIC(10, 4),

    -- Final Signal
    action_signal           VARCHAR(32) NOT NULL CHECK (
        action_signal IN ('STRONG_BUY', 'ACTIONABLE_BUY', 'WAIT_FOR_BASE', 'HOLD_MONITOR', 'TRIM_50_PERCENT', 'EXIT_OVERVALUED_FULL', 'EXIT_FUNDAMENTAL_BREAK')
    ),
    PRIMARY KEY (ticker, as_of_date)
);

-- 5. 用戶持倉與自動化出貨警報
CREATE TABLE portfolio_positions (
    position_id             BIGSERIAL PRIMARY KEY,
    ticker                  VARCHAR(20) NOT NULL REFERENCES securities(ticker),
    strategy_tag            VARCHAR(40) NOT NULL, -- 'COMPOSITE', 'MAGIC_FORMULA', 'ACQUIRERS_MULTIPLE', 'TRENDING_VALUE', 'QUALITY_COMPOUNDER', 'NET_NET'
    entry_date              DATE NOT NULL,
    shares_held             NUMERIC(18, 6) NOT NULL,
    avg_cost_basis          NUMERIC(14, 4) NOT NULL,
    target_weight_pct       NUMERIC(6, 2) DEFAULT 5.00,
    is_open                 BOOLEAN NOT NULL DEFAULT TRUE,
    closed_date             DATE,
    close_reason            VARCHAR(64)
);

CREATE TABLE exit_alerts (
    alert_id                BIGSERIAL PRIMARY KEY,
    position_id             BIGINT NOT NULL REFERENCES portfolio_positions(position_id),
    ticker                  VARCHAR(20) NOT NULL,
    triggered_at            TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    rule_code               VARCHAR(16) NOT NULL CHECK (rule_code IN ('EXIT-01', 'EXIT-02', 'EXIT-03', 'EXIT-04', 'EXIT-05')),
    severity                VARCHAR(16) NOT NULL CHECK (severity IN ('CRITICAL', 'HIGH', 'SCHEDULED', 'MEDIUM', 'RISK_CAP')),
    recommended_action      VARCHAR(120) NOT NULL,
    trigger_snapshot_json   TEXT NOT NULL,
    acknowledged            BOOLEAN NOT NULL DEFAULT FALSE
);
```

---

## 第三部分：核心財務公式與策略預設規格

### 1. Stage 2 法證排雷硬性公式（Hard Gate）

凡符合任一否決條件，系統標記為 `REJECTED_TRAP`，直接從買入名單剔除，並於持倉監控觸發 `EXIT-01`：

- **Beneish M-Score（8 因子盈利操縱偵測，需當期 $t$ 與前期 $t-1$ 數據）**：
  - `DSRI` = `(AR_t / Rev_t) / (AR_{t-1} / Rev_{t-1})`
  - `GMI` = `(GP_{t-1} / Rev_{t-1}) / (GP_t / Rev_t)`
  - `AQI` = `(1 - (CA_t + PPE_t) / TA_t) / (1 - (CA_{t-1} + PPE_{t-1}) / TA_{t-1})`
  - `SGI` = `Rev_t / Rev_{t-1}`
  - `DEPI` = `(Dep_{t-1} / (Dep_{t-1} + PPE_{t-1})) / (Dep_t / (Dep_t + PPE_t))`
  - `SGAI` = `(SGA_t / Rev_t) / (SGA_{t-1} / Rev_{t-1})`
  - `LVGI` = `((CL_t + LTD_t) / TA_t) / ((CL_{t-1} + LTD_{t-1}) / TA_{t-1})`
  - `TATA` = `(Net_Income_t - CFO_t) / TA_t`
  - **公式**：`M = -4.84 + 0.92*DSRI + 0.528*GMI + 0.404*AQI + 0.892*SGI + 0.115*DEPI - 0.172*SGAI + 4.679*TATA - 0.327*LVGI`
  - **門檻**：`M > -1.78` → **硬性否決**；`-2.22 <= M <= -1.78` → 黃燈警告；`M < -2.22` → 安全。

- **Altman Z-Score（非金融股破產偵測）**：
  - `Z = 1.2*(WC/TA) + 1.4*(RE/TA) + 3.3*(EBIT/TA) + 0.6*(MarketCap/TL) + 1.0*(Rev/TA)`，其中 `WC = CA - CL`
  - **門檻**：`Z < 1.81` → **硬性否決**；`1.81 <= Z <= 2.99` → 灰區警示；`Z > 2.99` → 安全。

- **Sloan 應計比率（Accruals Ratio）**：
  - `Accruals = (Net_Income - CFO) / ((TA_t + TA_{t-1}) / 2)`
  - **門檻**：`Accruals > 0.12` → **硬性否決**；`> 0.10` → 警示；`<= 0.05` → 優良。

### 2. Piotroski F-Score（全部 9 項二元規則，每項 0 或 1 分）

| 編號 | 類別 | 條件（滿足得 1 分，否則 0 分） |
| :--- | :--- | :--- |
| F1 | 盈利 | `ROA_t = Net_Income_t / TA_{t-1} > 0` |
| F2 | 盈利 | `CFO_t > 0` |
| F3 | 盈利 | `ROA_t > ROA_{t-1}` |
| F4 | 盈利 | `CFO_t > Net_Income_t`（現金流品質優於賬面淨利） |
| F5 | 槓桿 | `(LTD_t / Avg_TA_t) < (LTD_{t-1} / Avg_TA_{t-1})`（長期負債率下降或無長債） |
| F6 | 流動性 | `(CA_t / CL_t) > (CA_{t-1} / CL_{t-1})`（流動比率上升） |
| F7 | 股本 | `Shares_Diluted_t <= Shares_Diluted_{t-1}`（過去一年無增發攤薄） |
| F8 | 效率 | `(GP_t / Rev_t) > (GP_{t-1} / Rev_{t-1})`（毛利率提升） |
| F9 | 效率 | `(Rev_t / TA_{t-1}) > (Rev_{t-1} / TA_{t-2})`（資產周轉率提升） |

### 3. 五大可切換實證策略預設（Strategy Presets）

| 策略 Preset | 篩選與排序規則 | 預設換倉 / 持有邏輯 |
| :--- | :--- | :--- |
| `COMPOSITE_ALPHA`（預設） | 通過硬性排雷後，按 `0.40*Val + 0.30*Qual + 0.15*(FScore/9*100) + 0.15*Safety` 排序，取 `total_score >= 75` 且股價落入買入區間 | 基本面與估值觸發（EXIT-01/02/04/05） |
| `MAGIC_FORMULA` | 剔除金融及公用股；按 `EBIT / EV` 與 `EBIT / (NWC + PPE_net)` 兩項排名總和由小到大取前 30 名 | 每 12 個月機械換倉（EXIT-03） |
| `ACQUIRERS_MULTIPLE` | 通過排雷後，按最低 `EV / EBIT`（限 `EBIT > 0`）排序取前 30 名 | 每 12 個月機械換倉（EXIT-03） |
| `TRENDING_VALUE` | 計算 6 因子複合價值分（P/E, P/B, P/S, P/CF, EV/EBITDA, Shareholder Yield）取最便宜前 10%，再按 `momentum_6m` 由高至低取前 25 名 | 每 12 個月機械換倉（EXIT-03） |
| `QUALITY_COMPOUNDER` | `ROIC_5y_median >= 15%`、`ROIC > WACC + 5%`、`F-Score >= 7`、`Net Debt/EBITDA < 2.0`、`Beta < 1.1`，按 `Price / IV_Base` 由低至高排序 | 長期複利持有，僅於 `EXIT-01` 或 `Price >= 1.35*IV` 出貨 |
| `DEEP_VALUE_NETNET` | `MarketCap < 0.67 * (CA - Total_Liabilities)` 且 `CFO > 0`（或過去一年現金燃燒率低） | 觸及 `1.0 * NCAV` 或 24 個月期滿離場 |

---

## 第四部分：買入價格區間與反向 DCF 運算規格

### 1. 三重內在價值（Intrinsic Value）合成

1. **保守業主盈餘 DCF（權重 45%）**：
   - `Owner_Earnings = CFO - CapEx - Stock_Based_Comp`（若歷史波動大，取過去 3 年均值）。
   - 前 5 年增長率 `g1 = clamp(fcf_cagr_5y, 0.02, 0.12)`；第 6–10 年線性遞減至 `0.05`；永續增長率 `g_term = 0.025`。
   - 折現率 `r = 0.10`（一般大型及穩健股）或 `0.12`（市值 < $2B 或 `Beta > 1.3`）。
   - `IV_DCF = (Sum(PV_Year1_to_10) + PV_TerminalValue + Cash - Total_Debt) / Shares_Diluted`。

2. **正常化 EV/EBIT 倍數估值（權重 35%）**：
   - `Target_Multiple = min(median_5y_ev_ebit, sector_peer_median_ev_ebit, 15.0)`。
   - 若 `is_cyclical = TRUE`，`Normalized_EBIT = median_5y_to_10y(ebit)`；否則取 `ttm_ebit`。
   - `IV_Multiple = (Target_Multiple * Normalized_EBIT + Cash - Total_Debt) / Shares_Diluted`。

3. **正常化 FCF 收益率估值（權重 20%）**：
   - `Target_FCF_Yield = max(median_5y_fcf_yield, 0.065)`（對應不高於約 15.4 倍 FCF）。
   - `IV_FCF = (Normalized_Owner_Earnings / Target_FCF_Yield) / Shares_Diluted`。

4. **合成中樞與動態安全邊際**：
   - `IV_Base = 0.45 * IV_DCF + 0.35 * IV_Multiple + 0.20 * IV_FCF`
   - 優質護城河股（`ROIC_5y >= 15%` 且 `F-Score >= 7` 且 `Beta < 1.0`）：`MoS = 25%`
   - 一般價值股或週期股：`MoS = 35%`
   - 深度價值、轉機股或小盤股：`MoS = 45%`
   - `Buy_Ceiling = IV_Base * (1 - MoS)`；`Strong_Buy = IV_Base * (1 - MoS - 0.10)`

### 2. Reverse DCF 隱含增長率求解器（Binary Search Pseudocode）

```python
def solve_reverse_dcf(current_price: float, fcf_per_share: float,
                      net_cash_per_share: float, hurdle_rate: float = 0.10,
                      terminal_g: float = 0.025) -> float | None:
    if fcf_per_share <= 0 or current_price <= 0:
        return None
    low, high = -0.30, 0.60
    for _ in range(60):
        mid = (low + high) / 2
        est_price = two_stage_dcf_per_share(fcf_per_share, mid, hurdle_rate, terminal_g) + net_cash_per_share
        if est_price < current_price:
            low = mid
        else:
            high = mid
    return round((low + high) / 2, 4)  # Market-implied 5Y annual FCF growth rate
```

---

## 第五部分：自動化出貨決策狀態機（Exit Engine）

每日收市後及每逢新財報入庫時，批次掃描所有 `portfolio_positions (is_open = TRUE)`，按優先級由高至低評估：

| 優先級 | 規則編號 | 觸發條件 | 系統動作與通知內容 |
| :--- | :--- | :--- | :--- |
| 1 | `EXIT-01` | `beneish_m_score > -1.78` OR `altman_z_score < 1.81` OR `piotroski_f_score <= 3` OR (`roic < wacc` 連續 2 財年) | `CRITICAL`：建議立即 100% 清倉，附上惡化指標明細。 |
| 2 | `EXIT-02` | 深度價值股 `price >= 1.15 * iv_base`；優質複利股 `price >= 1.20 * iv_base`（減倉 50%）或 `>= 1.35 * iv_base`（全數清倉） | `HIGH`：觸發階梯出貨或清倉指令，顯示當前 `Price/IV` 與預期剩餘 IRR。 |
| 3 | `EXIT-03` | 量化策略籃子持倉滿 365 天（或 11–13 個月稅務窗口）且新排名跌出前 25%–30% | `SCHEDULED`：列入年度再平衡賣出清單，自動匹配最新前 25 名候選股。 |
| 4 | `EXIT-04` | 觀察名單候選股 B 滿足 `expected_irr(B) - expected_irr(A) >= 6%` 且 `qual_score(B) >= qual_score(A)` | `MEDIUM`：推送「機會成本置換建議」，並排比較 A 與 B 的估值及質素。 |
| 5 | `EXIT-05` | 單一持倉市值佔組合總值 `> 15%`（或用戶自訂上限 20%）且未觸發 EXIT-01/02 | `RISK_CAP`：建議修剪超額部位回落至 `10%–12%`，保留核心複利倉位。 |

---

## 第六部分：UI 頁面架構與 MVP 驗收清單

1. **Screener Dashboard（多策略選股主頁）**：
   - 頂部一鍵切換 6 套預設策略（Composite Alpha、Magic Formula、Acquirer's Multiple、Trending Value、Quality Compounder、Net-Net）。
   - 支援篩選欄位：市場/行業、市值下限、只看通過法證排雷（預設開啟）、只看處於買入區間（`ACTIONABLE_BUY` / `STRONG_BUY`）。
   - 表格顯示：代號、現價、`IV_Base`、安全邊際折讓 %、`EV/EBIT`、`ROIC`、`F-Score`、`Total Score`、行動標籤。

2. **Stock Deep-Dive & Valuation Gauge（單股分析與買入區間頁）**：
   - **法證體檢燈號列**：Beneish M-Score、Altman Z-Score、Sloan Accruals、Piotroski F-Score（可展開 9 項明細）。
   - **買入/賣出估值尺（Valuation Band Bar）**：直觀標示現價位於「強力買入 / 標準買入 / 持有 / 減倉 / 清倉」哪個區段。
   - **互動式 DCF 與 Reverse DCF 面板**：顯示市場隱含增長率 vs 過去 5 年實際增長率，並允許用戶微調折現率與永續增長率即時重算。

3. **Portfolio & Exit Alert Center（持倉與出貨監控中心）**：
   - 顯示每個持倉的成本價、當前權重、`Price / IV`、季度 F-Score 變化趨勢。
   - 頂部集中顯示未確認的 `EXIT-01` 至 `EXIT-05` 警報卡片，支援一鍵標記「已執行」或「忽略並記錄理由」。

4. **MVP 自動化單元測試必驗項目（交給 Antigravity 編寫 Test Suite）**：
   - 驗證 `available_date` 查詢在 `filing_date` 為空時自動加 90 天，絕不洩漏未來財報。
   - 驗證銀行股（如 JPM）與 REITs（如 O）自動分流，不出現異常 `EV/EBIT` 或錯誤的 `Altman Z < 1.81` 誤報。
   - 驗證 `solve_reverse_dcf()` 在負 FCF 時安全回傳 `None` 而非死循環或拋出異常。
   - 驗證 `EXIT-01` 優先級嚴格高於 `EXIT-02` 與 `EXIT-05`。
