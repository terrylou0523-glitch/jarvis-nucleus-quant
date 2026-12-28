# Jarvis 測試與版本

本專案的版本號只追蹤原始碼，與策略名稱和每日行情日期分開。請用 Python 3.12 和 Node.js 24，在 repo 根目錄執行以下指令。安裝依賴需要網絡，測試使用本機資料和模擬服務，不需要券商帳戶、行情金鑰或付費 API。

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r market_engine/requirements.txt -r backend/requirements.txt pytest==8.4.2
python -m pytest -q tests/test_scan_contract.py tests/test_v62_schedule.py tests/test_coverage_repair.py backend/tests/test_scan_cycle.py backend/tests/test_edgar_daily.py backend/tests/test_disclosures.py backend/tests/test_research_snapshot.py backend/tests/test_data_services.py backend/tests/test_scanner_recovery.py backend/tests/test_closing_marks.py backend/tests/test_p10_basis.py
(cd market_engine && python -c 'import run; run.check()')
(cd integrated-app && npm ci --ignore-scripts --no-audit --no-fund && npm test)
```

這組測試涵蓋掃描紀錄、候選評分分母、節假日、測試用 Git 倉庫、預覽版介面、Worker 與日誌。實際行情是否齊備、正式部署、券商登入和排程是否準時要另外核對。

## 版本管理

每次提交 pull request 或更新 main，GitHub Actions 會執行測試及版本檢查。也可在 Actions 手動執行。工作流程只有讀取權限。

- `python3 .github/version.py` 會驗證 `VERSION` 和 `CHANGELOG.md`。版本格式為香港日期加當日修訂號，例如 `2026.12.28.1`。
- 準備新版本時執行 `python3 .github/version.py --bump "簡述改動"`。同日再更新會增加修訂號。將兩個檔案連同變更一併提交。
- 合併後如要標記正式版本，先確認本機 main 已同步且測試通過。執行 `python3 .github/version.py --tag` 會在乾淨的 main 建立本機註釋標籤，拒絕覆寫同名標籤。確認後用 `git push origin "refs/tags/v$(cat VERSION)"` 單獨發佈該標籤。

## 排程與數據驗收

V6.2 以實際紐約時間和 XNYS 日曆判定開市、正常收市及提早收市。排程只喚醒程式。每個交易日的 OPEN 和 CLOSE 各自記錄，使用七日內來自主分支指定工作流程的回條去重。開市遲到或錯過會標記並報錯，缺資料會保留重試機會。收市補取以 36 小時或下一次收市中較早者為限。推送執行 CHECK，不能證明定時任務準時。

每次全市場掃描核對 scan-status.json 的 ready、last_ready_at、coverage、unscored 及 filing_checks。三組候選及各組剔除基金後的公司覆蓋均要達到 90%，並通過原有時點、市況及報價檢查。部份掃描會明示警告，不會覆蓋同一交易日已核實結果。快取只補查缺項，補查失敗會保留原有待核實狀態。

2026-12-24 的申報檢查依據 [SEC 公司申報 API](https://www.sec.gov/search-filings/edgar-application-programming-interfaces) 同 [EDGAR 休息公告](https://www.sec.gov/submit-filings/edgar-news-announcements/edgar-will-be-closed-dec-24-2026-dec-25-2026)。參考檔保留實際觀察時間、CIK 和來源雜湊。以 backend/scripts/review_filings.py 讀取保存的 SEC 回應及上次發行人名冊可重建參考檔。只用於核對當日之前已公開的申報及事件，不會把後來收集的財報數值倒填。其後日期必須再核對。

另有 46 家公司的 253 列補充財報，附 10-Q 或 10-K 申報編號、三表來源和查核時間。2026-12-28 之前不可用。當日及往後必須以該交易日核對的 SEC 報告和事件重驗，若有當日新申報、更正或身份不符則停用。補充資料只供研究。

## 半日市、缺漏及交易限制

- 交易日開收市用 XNYS。已封存模擬成交及候選清單不重算。只可用原掃描當時已知嘅合資格收市價補估值。ETF 單日回報須有下一次開市前已保存、同一策略方向且起訖日正確嘅資料。來源證明見發佈資料內嘅 valuation_repairs 同 etf_repairs。
- scan-status.json 嘅 scan.windows 最多保留 25 個時段。missed 表示當時段未見發佈，partial 表示已掃但未達標。其後只補算當下最新交易日，唔會倒填。排程重複時，部分結果冷卻五分鐘後最多補一次。V6.2 當次自動執行可就不完整來源重取一次，仍須通過收市日、欄位及時間驗證。
- 12 月 28 日補充覆核含 69 家公司、145 份 6-K 同 207 份財務表核對資料。按公司、申報編號、申報日期及原資料摘要值比對，遇新事件、修訂、資料過期或證據不齊即停用。補充報表只限研究。
- ready 只代表排名資料達標。entry_ready 必須有至少一份通過完整風控及雙邊時間檢查嘅報告。即使兩者都成立，程式亦無下單權限。models 只描述本輪大市回覆，不代表私人日誌已收到報告。
