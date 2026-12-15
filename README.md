# J.A.R.V.I.S. NUCLEUS Quant OS — Cloud Full-Stack + iPhone 16 Pro PWA

雙引擎量化投資與風控系統（**實證價值投資 Engine A** × **Mark Minervini Stage 2 VCP 動能 Engine B**），內建 **100% 全美交易所實掃（7,350+ 美股）**、**全球宏觀經濟與即時財經新聞影響分析**、**個人持倉風控盾（SHIELD）**、**系統自動實盤回測倉**，以及預留 **Gemini 2.5 Flash AI 分析介面**。

## Jarvis 整合版

[開啟 Jarvis 整合版](https://jarvis-futu-52q.xtgmdzwtt5.chatgpt.site/)（限擁有人登入） · [公開研究版](https://terrylou0523-glitch.github.io/jarvis-nucleus-quant/) · [整合版原始碼、測試及建置說明](./integrated-app/)

「我的倉」內可連接富途唯讀行情、資產及持倉，亦可將選定嘅美股長倉加入本機風控。「個股」支援同日收市價核對。GitHub Pages 發佈公開市場數據，富途授權及查詢由受保護嘅 Worker 處理。

### 每日選股

進入「選股」直接看「優先名單」，系統按已核實的 SPY 含息收市自動切換牛熊。點頂部的牛熊標籤可查看主策略、風險上限與切換條件。「更多分析」保留共振、價值和動能篩選。「策略 → 紙上組合」按類別整理模擬持倉和交易紀錄。查閱其他組合不影響每日排名。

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
