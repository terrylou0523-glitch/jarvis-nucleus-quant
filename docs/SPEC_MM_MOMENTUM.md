# 超級績效 MM 動能投資策略實證檢核與選股系統開發規格書（Tier 1 Verified Core Reference）

來源：`https://share.gemini.google/hUO2Tv60PXCM`

## 1. 實證邊界與兩層架構
- **Tier 1 Verified Core**：完成數學推導、期望值與滑價敏感度矩陣推導、3,000 條路徑 Markov Regime-Switching 蒙地卡羅模擬，以及合成股價時間序列演算法單元測試。
- **Tier 2 Unverified Schema**：盈利/營收成長、利潤率、ROE、股本與流通股數、機構籌碼、同產業通過率、大盤指數狀態等欄位保留作點對點（Point-in-Time）可選擴充，未經無生存者偏差歷史回測驗證前不應寫死為強制選股門檻。

## 2. 期望值與滑價敏感度核心公式
$$E = W \cdot R_{\text{win}} - (1 - W) \cdot R_{\text{loss}}$$
- 理想停損 `-1.0R` 對比跳空/滑價惡化 `-1.35R`：40% 勝率 + 2.0R 獲利在 `-1.0R` 為 `+0.200R`，在 `-1.35R` 跌至 `-0.010R`；須達到平均獲利 `>= 2.5R` 或勝率 `>= 45%` + `>= 2.0R` 方具抗滑價韌性。

## 3. Tier 1 趨勢模板、Weighted RS 與雙軌 VCP
1. **Weighted RS Raw & 1–99 Cross-Sectional Rank**（需 `>= 253` 個交易日，排除 NaN 後截面排名）：
   $$\text{RS}_{\text{raw}} = 0.4 \cdot R_{63d} + 0.2 \cdot R_{126d} + 0.2 \cdot R_{189d} + 0.2 \cdot R_{252d}$$
   `rs_rank = round(pct_rank * 98 + 1)`
2. **Stage 2 Trend Template（8 項強制條件，基本需 `>= 252` 日，啟用 3b 4 個月 SMA200 斜率需 `>= 284` 日）**：
   - `Close > SMA150` 且 `Close > SMA200`
   - `SMA150 > SMA200`
   - `SMA200[-1] > SMA200[-22]`（進階 3b：`SMA200[-1] > SMA200[-85]`）
   - `SMA50 > SMA150` 且 `SMA50 > SMA200`
   - `Close > SMA50`
   - `Close >= 1.25 * Low_52w`（進階 6b：`>= 1.30 * Low_52w`）
   - `Close >= 0.75 * High_52w`
   - `rs_rank >= 70`
3. **75 日混合式分段量化 VCP 偵測器（權重 40/20/20/20，建議門檻 `vcp_score_100 >= 60` 且 `d3 <= 0.08`）**：
   - 75 日均分為三段各 25 日，回撤深度 `d_i = (High_max - Low_min) / High_max`，檢核 `d1 > d2 > d3` 且 `d1 <= 0.35` 且 `d3 <= 0.08`（40 分）
   - `ATR(10) / ATR(50) < 0.75`（20 分）
   - `Vol_SMA5 / Vol_SMA50 < 0.75`（20 分）
   - `BBW = 4 * Std20 / SMA20` 位於過去 120 日最緊縮 25% 區間（`pct_rank <= 0.25`）（20 分）
4. **Swing-Wave 極值 VCP 偵測器**：`scipy.signal.argrelextrema`（`order` 4–5）抓出局部波峰波谷，計算 `(Peak - Trough) / Peak * 100%` 並檢核單調遞減。

## 4. 買入區間、停損界線與倉位公式（`compute_trade_plan`）
- 技術支撐停損：
  $$S_{\text{tech}} = \max\left(L_{\text{last}} - 0.2 \cdot \text{ATR}_{14},\ P \cdot (1 - \theta_{\max})\right)$$
- 防雜訊停損：
  $$S_{\text{noise}} = P - 0.8 \cdot \text{ATR}_{14}$$
- 最終停損價：
  $$S = \max\left(\min(S_{\text{tech}}, S_{\text{noise}}),\ P \cdot (1 - \theta_{\max})\right)$$
- 買入價格區間（$\theta_{\max} = 0.08$，$c_{\max} = 0.03$）：
  $$B_{\text{low}} = P,\quad E_{\text{cap}} = \frac{S}{1 - \theta_{\max}},\quad B_{\text{high}} = \min\left(P \cdot (1 + c_{\max}),\ E_{\text{cap}}\right)$$
- 標準下單股數（$w_{\max} = 0.25$）：
  $$\text{Shares} = \min\left(\left\lfloor \frac{\text{Equity} \cdot r_{\text{tier}}}{P - S} \right\rfloor,\ \left\lfloor \frac{\text{Equity} \cdot w_{\max}}{P} \right\rfloor\right)$$
- 若 `(P - L_last) / P > 0.08`，標記為「鬆散基底警告（Loose Base Warning）」。

## 5. 漸進式曝險管理（`ProgressiveRiskManager`，`0.25%–1.5%`）
- 僅於部位完全平倉結算（`shares_rem == 0`）時觸發狀態更新：
  - 連虧 `>= 2` 筆：風險減半（下限 `0.0025`）。
  - 目前風險 `< 0.0075` 且出現單筆獲利：先恢復至 `0.0075`。
  - 連勝 `>= 2` 筆：當前檔位 `* 1.5`（若原已 `>= 0.01` 則直接升至上限 `0.015`）。

## 6. 七階段出貨與動態倉位管理狀態機（`evaluate_exit_signals`）
1. `HARD_STOP_EXIT`：`Low <= stop_loss` -> 賣出 100%，立即中止後續評估。
2. `SQUAT_WARNING_TIGHTEN_STOP`：`days_held <= 3 and Close < entry * 0.985 and Vol > 1.3 * avg_vol50` -> 賣出 50%，執行層收緊剩餘倉位停損。
3. `MOVE_STOP_TO_BREAKEVEN`：`not free_roll_active and R_mult >= 1.5` -> 0%，`free_roll_active = True`，`stop_loss = max(stop_loss, round(entry * 1.002, 2))`。
4. `SELL_INTO_STRENGTH_PARTIAL`：`not partial_sold_2r and R_mult >= 2.5` -> 50%，`partial_sold_2r = True`。
5. `CLIMAX_TOP_EXIT`：`Close / SMA200 - 1 > 0.70 and Vol > 2.5 * avg_vol50 and close_pos < 0.4`（若 `High == Low` 則 `close_pos = 0.5`）-> 100%。
6a. `WEAKNESS_EXIT_50SMA`：`Close < SMA50 and Vol > 1.2 * avg_vol50` -> 100%。
6b. `TRAILING_PARTIAL_21EMA`：不滿足 6a 且 `free_roll_active and Close < EMA21 and Vol > 1.3 * avg_vol50` -> 50%。
7. `EARNINGS_RISK_REDUCE`：`days_to_earnings is not None and days_to_earnings <= 2 and cushion_pct < 12.0` -> 100%。
- 工程防呆：`evaluate_exit_signals` 不直接修改 `shares_rem`；停損單調不減（`new_stop >= current_stop`）；執行層收到 100% 平倉時覆蓋同日 50% 指令。
