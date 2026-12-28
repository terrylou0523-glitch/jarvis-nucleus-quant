# Jarvis 測試與版本

本專案的版本號只追蹤原始碼，與策略名稱和每日行情日期分開。請用 Python 3.12 和 Node.js 24，在 repo 根目錄執行以下指令。安裝依賴需要網絡，測試使用本機資料和模擬服務，不需要券商帳戶、行情金鑰或付費 API。

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r market_engine/requirements.txt pytest==8.4.2
python -m pytest -q tests/test_scan_contract.py backend/tests/test_scan_cycle.py
(cd market_engine && python -c 'import run; run.check()')
(cd integrated-app && npm ci --ignore-scripts --no-audit --no-fund && npm test)
```

這組測試涵蓋掃描紀錄、候選評分分母、節假日、測試用 Git 倉庫、預覽版介面、Worker 與日誌。實際行情是否齊備、正式部署、券商登入和排程是否準時要另外核對。

## 版本管理

每次提交 pull request 或更新 main，GitHub Actions 會執行測試及版本檢查。也可在 Actions 手動執行。工作流程只有讀取權限。

- `python3 .github/version.py` 會驗證 `VERSION` 和 `CHANGELOG.md`。版本格式為香港日期加當日修訂號，例如 `2026.12.28.1`。
- 準備新版本時執行 `python3 .github/version.py --bump "簡述改動"`。同日再更新會增加修訂號。將兩個檔案連同變更一併提交。
- 合併後如要標記正式版本，先確認本機 main 已同步且測試通過。執行 `python3 .github/version.py --tag` 會在乾淨的 main 建立本機註釋標籤，拒絕覆寫同名標籤。確認後用 `git push origin "refs/tags/v$(cat VERSION)"` 單獨發佈該標籤。
