# J.A.R.V.I.S. NUCLEUS Quant OS — Cloud Full-Stack + iPhone 16 Pro PWA

雙引擎量化投資與風控系統（**實證價值投資 Engine A** × **Mark Minervini Stage 2 VCP 動能 Engine B**），內建 **100% 全美交易所實掃（7,350+ 美股）**、**全球宏觀經濟與即時財經新聞影響分析**、**個人持倉風控盾（SHIELD）**、**系統自動實盤回測倉**，以及預留 **Gemini 2.5 Flash AI 分析介面**。

## Jarvis 整合版

[開啟 Jarvis 整合版](https://jarvis-futu-52q.xtgmdzwtt5.chatgpt.site/)（限擁有人登入） · [公開研究版](https://terrylou0523-glitch.github.io/jarvis-nucleus-quant/) · [整合版原始碼、測試及建置說明](./integrated-app/)

「我的倉」內可連接富途唯讀行情、資產及持倉，亦可將選定嘅美股長倉加入本機風控。「個股」支援同日收市價核對。GitHub Pages 發佈公開市場數據，富途授權及查詢由受保護嘅 Worker 處理。

### 每日選股

進入「選股」直接看「優先名單」，系統按已核實的 SPY 含息收市自動切換牛熊。點頂部的牛熊標籤可查看主策略、風險上限與切換條件。「更多分析」保留共振、價值和動能篩選。「策略 → 紙上組合」按類別整理模擬持倉和交易紀錄。查閱其他組合不影響每日排名。

### 自動掃描與補掃

「首頁 → 美股市況」顯示上次成功掃描的香港時間。展開後可分辨美股收市日、定時執行、手動掃描和程式更新。掃描在 GitHub Actions 執行，無需開啟 App 或連接富途。

| 香港時間 | 目標日 |
| --- | --- |
| 06:30、08:00、12:00、17:00 | 星期二至六 |
| 21:00 | 星期一至五 |

[執行紀錄](https://github.com/terrylou0523-glitch/jarvis-nucleus-quant/actions/workflows/daily-scan-and-deploy.yml) 包含輕量檢查。「Check actual coverage」會列出目標時段，`covered` 表示該時段已有合格掃描。只有完成全市場檢查並發佈的資料才更新首頁。排程可能延遲或被略過，下一次執行會檢查是否需要補掃。多個錯過的時段會合併成一次當前掃描，歷史紀錄不會倒填。

掃描器依紐約交易所日曆核對收市，涵蓋假期、夏令時間和提早收市。短暫網絡或報價錯誤會等 45 秒重試一次，重試時從上次發佈的歷史重新開始，停用額外 AI 呼叫。每個時段的部分結果最多觸發一次額外排程補掃。發佈會核對名單、圖表和每隻股票的篩選紀錄，推送失敗可重試同一個版本。詳見[整合版更新說明](integrated-app/README.md#掃描狀態)。

完整逐股紀錄保存在 [GitHub 掃描檔案庫](https://github.com/terrylou0523-glitch/jarvis-nucleus-quant/tree/gh-pages/history/scans)，檔名為 UTC 開始時間。網站提供最近 12 輪下載，另外保留本版和前兩版引用的紙上組合、報價補核及掃描原檔。舊連結如已超出網站保留範圍，可在檔案庫按同名檔案下載。發佈前會檢查舊掃描有沒有被改寫或刪除。回測和掃描器繼續讀取完整檔案庫。

### 資料核對與限流

- **代號與名冊**　逐項比對交易所名冊和報價源，另列名冊以外的代號。紐交所及 NYSE American 的單位、認股權證和供股權，需同時核對 ACT、CQS、Nasdaq 代號和證券名稱，才會轉為報價源寫法。查詢可用交易所代號、舊寫法或報價代號，例如 `AAC.U`、`AAC-U` 和 `AAC-UN`。不同股別各自保留，搜尋別名不會改動富途持倉或過往紀錄。
- **更新提示**　長開選股或主策略頁，逾時後會改為只供觀察。程式每分鐘、回到前景及從瀏覽器快取還原時重新核對時間，保留搜尋和篩選條件。這項檢查不會啟動掃描或查詢富途。選股頁的逐股篩選結果和名單一併發佈，發佈前會逐項比對下載檔，避免更新期間顯示另一輪的篩選原因。

每次都從上市名錄及全市場報價開始，逐個代號記錄結果。沒有當日報價、成交資料不足或缺少篩選指標的代號會列明原因。雙重訊號、趨勢和價值三組的整體及公司評分覆蓋率都要達 90%，並通過收市日核對，才會開放優先名單。補充財報和基金風險評分只作研究用途。

- **收市價**　Nasdaq 未發佈當日日線時，可核對同一交易日的正式收市時段報價。歷史日線到齊後，系統會核實代號、日期和開高低收，再按代號和交易日保存。當收市價稍微超出供應商日線範圍，必須另有同日收市報價確認該高位或低位，才可修正。系統保留原始數據，不改寫已完成的模擬紀錄。
- **日線暫缺**　長期圖表若只缺最後一日的收市價或調整收市價，系統會單獨查詢該交易日。兩份日線的開市價、最高價、最低價及成交量必須相符。開市競價超出日內範圍時，還須核對交易所公佈的開市價、收市價和相應高低位。同一收市日已有合格排名時，後續不完整的重掃會重試，並保留原版的時間與資料。
- **公司申報**　SEC 公佈每日申報清單後，系統比對前一工作日和當日的 master 及 JSON 檔案。只有代號及發行人識別碼相符、先前核對紀錄完整、兩日均沒有任何新申報的公司可沿用原財報日期。最遲七日後要再逐間核對。清單缺漏或兩個格式內容不符，會改用逐間查詢。遇到限流會停止該輪查詢，沒有核實的資料繼續列為待補。

### Wyckoff 吸籌觀察

在「首頁 → 美股市況」展開 Wyckoff，比較 SPY、QQQ、IWM 的價量及有效股票的階段分佈。在「選股 → 吸籌觀察」按階段及確認日期篩選。在「個股 → 吸籌」查看 90 日復權圖、反彈確認日、回測條件與失效位。歷史放量突破的配對結果未能確認穩定優勢，因此只供研究，不改變自動排名或倉位。

[研究報告與逐筆驗證](research/wyckoff/) ・ [事前規則](docs/wyckoff-protocol.md)

### P10 獨立模擬

在「策略 → 回測研究」展開「P10 模擬追蹤」，可看標普 500 牛熊狀態、交易所覆蓋、首二十名、收市日期和模擬成交。點「查看 P10 回測與風險」可比較不同股票池、時期和成本。1995–2024 年回測扣費年化 25.81%，近期申報股數池最大回撤 42.37%，高過預設 40% 上限。目前獨立模擬，沒有改動主策略或富途唯讀權限。[完整結果](docs/strategy-results-v15.md) · [試算重現及收市補核](research/strategy-v15/README.md)

## 1. 一鍵雲端上線（三選一）

### 方案 A：Render.com（推薦 · 免費 Blueprint 一鍵部署）
1. 登入 [Render Dashboard](https://dashboard.render.com/) → 點擊 **New + → Blueprint**。
2. 選擇此 GitHub Repository，Render 會自動讀取 [`render.yaml`](./render.yaml) 與 [`Dockerfile`](./Dockerfile)。
3. 點擊 **Apply**，等待約 2–3 分鐘即可取得永久 HTTPS 網址（例如 `https://jarvis-nucleus-quant.onrender.com`）。
4. （可選）日後想開啟 Gemini 2.5 Flash AI 深度個股簡報與宏觀日報，只需喺 Render → **Environment** 新增 `GEMINI_API_KEY` 即可生效。

### 方案 B：Railway（零設定 Docker 部署）
1. 登入 [Railway](https://railway.app/) → **New Project → Deploy from GitHub repo**。
2. 選擇此 Repository，Railway 會自動讀取 [`railway.json`](./railway.json) 建置並啟動。
3. 喺 **Settings → Networking → Generate Domain** 產生 HTTPS 網址；如欲啟用 Gemini AI，於 **Variables** 新增 `GEMINI_API_KEY`。

### 方案 C：Fly.io（香港機房 `hkg` + 持久磁碟）
```bash
fly launch --copy-config --yes
fly secrets set GEMINI_API_KEY="你的Key"   # 可選
fly deploy
```

### 方案 D：自架 VPS / 本機 Docker
```bash
docker compose up -d --build
# 服務監聽 http://localhost:8000
```

## 2. 安裝到 iPhone 16 Pro 主畫面（原生 App 體驗）
1. 用 iPhone **Safari** 打開你嘅雲端 HTTPS 網址。
2. 點擊底部 **分享（Share）按鈕** → 選擇 **「加入主畫面（Add to Home Screen）」**。
3. 桌面會出現 **J·N (J.A.R.V.I.S.)** 圖示，打開即係全螢幕無網址列嘅 iPhone 16 Pro 科幻量化終端。

## 3. 核心架構與環境變數
| 環境變數 | 預設值 | 說明 |
|---|---|---|
| `LIVE_DAILY_SCAN` | `true` (Docker) | 啟用每日至少一次全美 7,350+ 隻掛牌股實掃與動態抓入深度池 |
| `QUANT_DB_PATH` | `quant_dual_engine.db` | SQLite 資料庫路徑（雲端掛載持久磁碟建議設 `/data/quant_dual_engine.db`） |
| `GEMINI_API_KEY` | *(選填)* | 填入後自動啟用 Gemini 2.5 Flash 個股簡報與全球宏觀日報；未填時自動使用內建量化分析引擎 |

## 每日研究助手

GitHub Actions 收市後建立快照，分析宏觀新聞並為 AAPL、NVDA、KLAC 各產生一份研究簡報。股票頁可查看來源、報價日期、財報期末及折現假設。每次發佈使用獨立資料庫，行情或財報未能取得的股票會略過。伺服器時間為 UTC；工作流程在美國交易日以外也可能使用上一交易日收市價。

在 GitHub Settings → Secrets and variables → Actions 設定供應商。用 Variables 的 `STOCK_AI_PROVIDER`、`MACRO_AI_PROVIDER` 分別選擇個股和宏觀報告的供應商。

| Provider | Secrets | Variables（填入該 API 帳戶可用的模型 ID） |
|---|---|---|
| gemini | GEMINI_API_KEY | GEMINI_MODEL（選填） |
| openai | OPENAI_API_KEY | OPENAI_MODEL |
| anthropic | ANTHROPIC_API_KEY | ANTHROPIC_MODEL |
| xai | XAI_API_KEY | XAI_MODEL |

網頁訂閱及 API 額度各有獨立條款，請以供應商開發者平台顯示的可用額度為準。排程每項工作只選一家供應商。缺少密鑰、模型不可用或服務失敗時，簡報會顯示內建研究來源。密鑰只放在建置或後端環境。
