# 第十六輪　持股風控、止損與反彈觀察

[規則](../../docs/strategy-protocol-v16.md) · [事後安排](../../docs/strategy-controls-v16.md) · [結果及局限](../../docs/strategy-results-v16.md) · [上一輪資料](../strategy-v15/README.md)

程式只執行歷史重播。正式 App 由 [reversal.py](../../backend/app/reversal.py) 及 [risk_watch.py](../../backend/app/risk_watch.py) 讀取同一次掃描的日線和獨立模擬記錄。個人試算不讀取富途帳戶。研究沒有下單或自動換倉功能。

## 離線核對

在本目錄執行。Python 3.12、NumPy 和 pandas 就能核對已發佈數據。合成測試另需 pytest、DuckDB 及 SciPy。後端測試沿用 `backend/requirements.txt`。

~~~sh
sha256sum --check SHA256SUMS
python py/review16.py
python py/ui16.py --check
export PYTHONPATH=py:../../backend:../strategy-v10/py:../strategy-v8-9/py:../strategy-v8-9/settlement
python -m pytest -q py/test_v16.py ../../backend/tests/test_reversal_watch.py
~~~

- `review16.py` 讀取日末帳，對照第十五輪、費用、滾動回撤、訊號時間、配對和 App 使用的統計。`ui16.py` 不加 `--check` 時會把摘要寫入主程式的 HTML 範本。
- `risk_grid.csv` 包括 368 個情境。`bp` 是單邊成本基點，`lag=0` 表示下個收市，1 再延遲一日。`recovery` 只影響欠缺證據的結算。`hits` 只看年化，`joint_3y` 同時計回撤，僅在主成本情境輸出。`blocked` 為不可成交的目標股票項次，含同一停牌部位在不同調倉日的重複觀察。`cuts` 為觸發次數。
- `risk_daily.csv.gz` 包含成交前及成交後資產值。`turn` 與 `fee` 分別為交易總額及費用，單位為初始資本。`risk_log.csv.gz` 為策略指令，`risk_claims.csv` 為特殊結算。`reconcile.csv` 核對另一種交易費求解及前瞻倍數。`risk_blocks.csv` 按 63 日循環區塊抽樣 10,000 次，每次所有組共同抽相同日期，不重新搜尋規則。費前年內高位也計入最大回撤。`risk_gates.csv` 保留原有四段門檻。`crash_attribution.csv` 以 2026 年 6 月 22 日資產為分母，按持股、短債及交易費分拆至 7 月 29 日。`stop_slippage.csv.gz` 的損益為相對本次持有起點的含息變化。
- `events.csv.gz` 每隻、每輪、每法各一行。`onset` 為首次達到跌幅，`day` 為方法觸發，`floor` 為當時已知低位日，`entry` 為下個收市。`status63` 區分完整、期限未到、序列中斷、歷史結束、沒有訊號和觀察中。`held63` 評估之後第 1 至 63 個收市。`return63` 評估第 1 至 64 個收市，`joint63` 須守低且費後為正。`mae63` 為入場至離場最低收市相對入場跌幅，`adverse1063` 標記有否再跌至少 10%。`common63` 按同輪初跌後第 64 個收市離場，沒有入場則收益為零。`spaced` 為同一代碼同一規則的觸發至少相距 63 日。
- `reversal_grid.csv` 的 `held_count` 可較完整持有數多一，因為離場比守低觀察多等一日。`reversal_pairs.csv` 使用兩法都有完整收益的同一輪。`reversal_common.csv` 加入無交易輪次。`reversal_blocks.csv` 按開始年份重抽整組。`reversal_regime.csv` 按市況及訊號日等權重算。`extra_*.csv` 是後加八個市場，`entry_clocks*.csv` 比較固定等待及單純反彈，`reserve*.csv` 是留四分一資金等候的探索性組合。
- `prices_manifest.csv` 及 `extra_prices.csv` 保存供應商、日期和檔案雜湊。`vendor_recheck.csv` 及 `vendor_boundaries.csv` 記錄第二次更新的差異，`check_index_signals.csv` 核對 FRED。原始市場資料不隨報告分發，供應商可回溯修訂價格。歷史個股中的部分名稱沿用前期不具名識別碼。

## 從已備妥的歷史資料開始重播

先參照第八至十五輪準備原有輸入、股票別名、上市狀態、公司行動及申報檔。另需含歷史退市證券的授權日線。第十五輪資料產生步驟不能只靠最新股票名單代替。以下在 `strategy-v16` 目錄執行，將新結果放進獨立的臨時目錄。若前幾輪的資料放在其他地方，沿用各輪 `V*_HOME` 設定。`inputs16.py` 逐日核對三種成本的原 P10，原始面板不一致時停止。可只傳入所需範圍名稱重建指定面板。

~~~sh
export PYTHONPATH=py:../../backend:../strategy-v15/py:../strategy-v15/public:../strategy-v14/py:../strategy-v14/public:../strategy-v13/py:../strategy-v13/public:../strategy-v12/py:../strategy-v12/sources:../strategy-v11/py:../strategy-v10/py:../strategy-v8-9/py:../strategy-v8-9/settlement
export JDATA="$PWD/in"
export JOUT="$PWD/in/replay"
mkdir -p "$JOUT"
python py/inputs16.py
python py/risk16.py
python py/risk_checks16.py
python py/reconcile16.py
python py/bottom16.py
python py/summary16.py
python py/controls16.py
python py/reserve16.py
JDATA="$PWD/in/refresh" python py/revisions16.py
~~~

`JDATA` 為私人本機快取。`.npz` 保存日期、資產變動、可交易狀態和短債，`.json` 保存已知目標及結算證據。`source16.py` 使用各交易所時區，取 ETF 含分派日線及指數收市值，從不拿即時欄位冒充缺失的收市。首次取得的 ETF 到 2026 年 12 月 11 日，與可用短債日曆一致。重播可能因補線、拆股或供應商精度改變而與封存的結果不同。只有保留原始快取與相同軟件版本才有機會逐位重現。
