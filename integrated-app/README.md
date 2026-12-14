# Jarvis 整合版

[開啟 Jarvis](https://jarvis-futu-52q.xtgmdzwtt5.chatgpt.site/) 後，喺「我的倉 → 富途牛牛」選擇「只連接行情」或「連接行情及持倉」。富途官方處理登入。只申請「quote:read」及選用嘅「trade:read」，程式只可讀取報價、日線、賬戶列表、資產同持倉。

## 程式結構

- `sync-main.mjs` 由 [主程式](../backend/app/static/) 產生五個分頁及本地樣式。公開版同整合版共用同一份主程式原始碼。
- `boot.js` 載入 [掃描發佈程序](../backend/scripts/build_pages_pwa.py) 產生嘅完整市場快照。工作程式使用固定嘅公開資料網址，唔會附上持倉、賬戶資料或登入憑證。
- `index.html`、`app.js` 同 `app.css` 提供「我的倉」內嘅富途介面。只有手動揀選並確認嘅持倉會寫入本機。要由舊網址搬移紀錄，請使用「本機持倉 → 搬移本機持倉」匯出及匯入 JSON。檔案含成本及股數，請妥善保管。
- `worker.mjs` 處理 OAuth PKCE、加密 Cookie、來源驗證及富途 MCP 查詢。中斷連線會清除本機授權。如要撤銷富途端授權，請到富途控制台處理。

## 測試及預覽

使用 Node.js 22.13 或以上版本，在儲存庫根目錄執行以下指令。

~~~sh
cd integrated-app
npm ci
npm test
npm run dev
~~~

測試使用主程式內置公開樣本及模擬賬戶。預覽只監聽本機，停用真實富途授權。預設會讀取公開市場數據。離線預覽可先將公開嘅 `jarvis-data.json.gz` 解壓成 `.preview.snapshot.json`。如果要用已發佈嘅 AAPL、NVDA 同 KLAC 樣本重跑測試，可指定壓縮檔。

~~~sh
git show origin/gh-pages:jarvis-data.json.gz > /tmp/jarvis-data.json.gz
JARVIS_TEST_SNAPSHOT=/tmp/jarvis-data.json.gz npm test
~~~

## 正式建置及部署

1. 將已登記嘅富途 OAuth 用戶端識別碼放入建置環境變數 `FUTU_CLIENT_ID`。回調網址須與 `worker.mjs` 內 `ORIGIN` 加 `/futu/return` 完全一致。
2. 執行 `npm run build` 產生 `dist/server/index.js`。測試及預覽使用獨立輸出目錄。
3. 部署至限制擁有人存取嘅 Sites Worker。平台須驗證用戶並提供可信嘅 `oai-authenticated-user-id`。請勿直接信任外部請求自行提供嘅身份標頭。
4. 執行環境必須透過秘密設定提供 `SESSION_KEY`，請使用至少 32 位元組嘅隨機值。更換密鑰會令既有連線失效。請勿將正式設定、登入憑證或持倉檔案提交到 Git。

GitHub Pages 每日掃描會更新市場數據。整合版 Worker 嘅程式發佈由受保護嘅部署環境處理，推送至 GitHub 唔會自動更改正式版或存取權限。
