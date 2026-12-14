# P10 的獨立重算、轉用及前瞻追蹤

[原定問題](../../docs/strategy-protocol-v15.md) · [新增股數測試](../../docs/strategy-protocol-v15-extension.md) · [結果及限制](../../docs/strategy-results-v15.md) · [前一輪](../strategy-v14/README.md)

## 不必下載報價的覆核

從本目錄使用 Python 3.12、pandas、NumPy 及 pytest。日末淨值從 1 起步，成交日才扣費。重算年化、年度、滾動三年、基準和收市後回撤。原始帳本同時記錄收市交易前高位，因此費後淨值重算的回撤可略小於帳本。逐筆測試訊號嚴格早於交易，並核對股數和淨值兩套帳本。`out/claims.csv` 是各分支基準成本、正常及延遲一天的結算核對表。多個時段重用同一公司事件，列數不代表獨立事件。

~~~sh
python py/review15.py
python -m pytest -q py/test_v15.py
python ../build_validation.py --check
~~~

`out` 每組的 `grid` 列出成本及基準，`equity` 是日末淨值，`orders` 是 25 基點的調倉，`checks` 是壓力測試，`rebuild` 是另一套股數帳重算誤差。`resampling` 每次同時抽取基準與策略，保留 63 個交易日的連續片段。各段分開用現金開始。`linked` 表示連續持有，並無把不同股票池串接。`filings/coverage.csv` 列出每月全體、可核對股數、可核對報價、市值及最後名單。

## 原始資料重建

另需前幾輪的授權歷史日線、公司事件、永久代碼、各期會員、Vanguard N-PORT 及當期證券代碼對照檔。參考[第十四輪](../strategy-v14/README.md)的環境設定和資料來源，及第六輪的歷史日線。設置 `TAPE`、`OTHER_TYPES` 和 `FLOW_FOLDER`，後者須含 `crosswalk.csv` 與 `crosswalk/<acc>.json`。各輪的 `V6_HOME`、`V8_HOME`、`V10_HOME`、`V11_HOME`、`V12_HOME`、`V13_HOME` 和 `V14_HOME` 可指向不同的原始檔工作目錄。還需 DuckDB、rapidfuzz、lxml、httpx、SciPy、yfinance 和 orjson。遵守資料供應商條款，按 SEC 要求設定聯絡資料和速率限制。原始行情不隨庫發布。

~~~sh
mkdir -p in out
export PYTHONPATH=py:public:../../backend:../strategy-v14/py:../strategy-v14/public:../strategy-v13/py:../strategy-v13/public:../strategy-v12/py:../strategy-v12/sources:../strategy-v11/py:../strategy-v10/py:../strategy-v8-9/py:../strategy-v8-9/settlement
python py/replica15.py
python py/size15.py
python public/bulk15.py
python public/shares15.py
python public/class15.py
python public/masters15.py
python public/frozen15.py tickers
python public/universe15.py
python public/companies15.py
python public/months15.py
python public/splits15.py
python public/frozen15.py filings
python public/frozen15.py quotes
python public/frozen15.py verify
python public/actions15.py
python public/capital15.py
python py/bridge15.py
python py/transfer15.py
python public/priced15.py
python py/checks15.py
python py/paper15.py
python py/coverage15.py
python py/review15.py
~~~

`sources/reference.json` 固定 SEC 批次檔、21 份季度財務表、補充股價及月末檔的校驗值。`sources/covers.csv` 固定 815 份原始文件。`frozen15.py` 直接下載固定清單，毋須先以不完整資料產生初步市值。上述來源會更新，若當期檔案與存檔摘要不符，不應稱為同版重現。`sources/settlements.csv`、`evidence.csv` 和 `additional.csv` 保存六項補充公司事件、文件日期與換股條款。`out/boundary_recheck.csv` 保留修正舊行情終點前後的對照和月度排名檔摘要。`py/extend15.py` 只接續歷史檔終點前有足夠相同收市價的證券。

## 記帳與覆蓋測試

`paper15.py` 在本機以申報股數歷史池重建每月排名。先按照研究時的可用資料條件，以相同的月度名單測試模擬帳。這裏的時鐘是重播用的交易所日曆，沒有寫入任何前瞻日誌。研究本金在首個交易日收市成交前開始，故須移除前一晚上短債利息並按首日收市重訂 SPY 基數。再以 `coverage15.py` 獨立測試日線有缺口便跳過該月調倉，保留原持股。這個壓力測試只模擬日線檢查，無法還原當日供應商、即時申報名單或連線狀況。歷史帳對長期失去報價的收購股份可按事前定義的 20 日及已公布條款結算，線上帳遇到未核實的持股則暫停估值。

`recent_attribution.csv` 的 contribution 是以期初資產 1 美元計算，每日金額可直接加總，費用和短債獨立列出。峰谷期貢獻另除以高位資產。資產只計每段開市前已有的部位，收市後換倉不會取得當天漲幅。沒有以後來的表現改動任何交易。

## Jarvis

正式程式的純計算見 [p10.py](../../backend/app/p10.py)。[市場輸入](../../backend/app/p10_market.py)與[模擬帳](../../backend/app/p10_tracking.py)經既有全市場掃描發佈，獨立於富途帳戶及主策略。重建有日期的 SEC 名單備份用 `python public/reference15.py`。當 SEC 不能更新時，備份只供 30 日內預覽，禁止用作新訊號。`history/p10/YYYY-MM-DD.json.gz` 保存收市後的日誌。只有完整月末觀察可排入下一個交易日，錯過收市不補單，缺資料不當零回報。

## 控制牛熊切換時間

[比較協議](../../docs/strategy-attribution-v15.md)在 P10 研究後增加。用 `python py/compare15.py` 離線重算全部 72 組選股與牛熊切換對照。依各期的 `orders` 取首次及市況轉換的成交日，收市後調整 SPY，除息變動用同段 `equity` 的含息基準。對照組亦支付首次建倉及其後交易費。和主表免成本的指數有小差異。測試用迭代法另算扣費後股數和現金。

`out/cash_proxy.csv` 是歷史模擬每月套用的每日現金增值倍數。來源為前一個月 Fama–French 日頻無風險利率的算術平均，2026 年 12 月按原第十輪以前月底短債折現報價除以 252 近似。備有原始資料和上方環境時，`python py/compare15.py --rebuild-cash --write` 可重建現金假設、與第十和十二輪比較及寫入對照結果。

## 同日補核

生產掃描使用同一個早段行情批次讀取標普 500 價格指數。需有完整的同日 200 個有效收市價，並檢查轉換狀態。對距收市不足一分鐘的盤末報價，以及原本缺另一報價來源的證券，要求同日收市日線及有日期的獨立收市價作證。最大價格差須在一美仙或最低價 0.1% 以內，取兩者較大者。已知資料矛盾、超時或供應商拒絕均保留待核狀態。這個處理只影響獨立預覽。

如原始收市資料不完整，可在下一交易日開市前，於乾淨的 gh-pages 暫存工作樹執行以下指令。先確認行情服務已恢復，尊重供應商用量限制。私有輸入快取須放在公開工作樹以外。

~~~sh
python backend/scripts/refresh_p10.py --out-dir "$PAGES_STAGE" --cache "$PRIVATE_INPUT_CACHE/p10"
~~~

工具取最新公開掃描，核對收市日期、SPY 含息變動、SEC 名單與季度申報，重新檢查全體紀錄。只有完整檢驗通過才會準備新資料。原掃描不變，已完成的收市、過期收市及跨日補單均拒絕覆寫。檢查 `history/p10` 的資料來源、時間、名單摘要及前瞻帳本，並核對三個 JSON 快照和內嵌頁面後再發佈。交易所報價及證券資料齊備程度會影響實際可用性，未有保證每日或每個月末必定可用。

## 事後風險調整對照

依[事前列下的回歸方法](../../docs/strategy-exposure-v15.md)重現 [576 項](out/exposure.csv)解釋性比較，其中 432 項有至少 60 個完整月份。原始資料取自 [Kenneth R. French Data Library](https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/data_library.html)。在 2026 年 12 月 14 日下載的美國月度資料均截至 2026 年 10 月。兩個 zip 檔放入獨立資料夾，程式核對 SHA-256，以免新資料覆寫舊期結果。日後上游修訂時，須取對應存檔才可完全重現。

- [F-F_Research_Data_5_Factors_2x3_CSV.zip](https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/F-F_Research_Data_5_Factors_2x3_CSV.zip)
- [F-F_Momentum_Factor_CSV.zip](https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/F-F_Momentum_Factor_CSV.zip)

~~~sh
python py/exposure15.py "$FRENCH_FACTOR_FOLDER"
python py/check_exposure15.py "$FRENCH_FACTOR_FOLDER"
~~~

第一個指令需要 NumPy、pandas 及 SciPy。另以 QR 分解及七個月移動加總的 Bartlett 等價公式交叉核對。第二個指令使用 statsmodels 0.15.0，直接從月份轉換的位置取月末淨值，重新估計所有可用樣本及區間。最大絕對差異小於 0.000000000001。離線測試只需原有的 pandas 和 pytest，會核對日期、未估計項、校正及差額等式。

## 1970–94 年壓力測試和上線後核對

[預先寫下的情境](../../docs/strategy-early-v15.md)與 1995 年後的回測分開。`out/early` 內的 `grid.csv` 每列是一次起步、成本與回收組合。`switch` 在相同轉換日持 100% 或 25% 市值加權市場。`US` 使用市場本身。在 SPY 未全期存在的時代，P10 熊市的 25% 也用市場代替。所有提前終止的持股記錄見 `assumptions.csv`。`exit_checks.csv` 的日期比對只供事後核查。三個 `*_equity.csv.gz` 分別包括 13 條費後路徑，先各自由現金起步，不串連。`recovery_pct` 留空代表該路徑沒有退市假設。

只需已發表檔案即可重新計算每日淨值衍生的績效、每年及滾動三年回報、交易日次序、1987 年 10 月 19 日回報及 Jarvis 內對應數字。

~~~sh
python py/review_early15.py
python -m pytest -q py/test_v15.py ../strategy-v14/py/test_v14.py
~~~

由原始資料重建須按上文設置環境和依賴項，包括第八輪 1968 至 1994 年股票日線分區、公司鏈接、標普 500 指數及利率。`early_exits15.py` 另需 `TAPE`、`OTHER_TYPES` 和由 [ASU 回報工作簿](https://wpcarey.asu.edu/sites/default/files/2024-07/CRSPCompoundRets.CommonStocks.xlsx)匯出的 `$V8_HOME/investigation/asu0.csv`，四欄依次為 `name,first,last,cum`，取第一個工作表 A、B、C、E 欄。工作簿 SHA-256 為 `66ea1ebe5386bbab22426c3e3ee3b0dfdf7d37ad37a53488ba766f0e25a0d5b7`。為免混入日後資料，外部配對數字不會被交易程式讀取。

~~~sh
python py/early15.py
python py/early_exits15.py
python py/review_early15.py
~~~

前瞻查詢只在完整觀察產生後寫出 `history/p10/lookup/YYYY-MM-DD.json.gz`，以觀察時間及原有市值名單摘要核對，獨立於模擬交易帳。同日重查會由全市場重新開始。若資料不完整，只載入先前核實的同日明細，不能將更晚快照的價格放入較早的名次。首次完整紀錄與原始掃描的來源見[上線說明](../../docs/strategy-results-v15.md)。

## 持有期和起始月份

執行 `python py/horizons15.py` 會以原資產路徑核對 99 條 P10 路徑各六個持有期。詳見[事前規格](../../docs/strategy-horizons-v15.md)。結果只描述已見歷史。主表 `out/horizons.csv` 保留不足年期的組合，詳表 `out/horizon_windows.csv.gz` 有每個可用月份的起迄日、策略及基準年化、期內每日費後最大回撤及首月起不重疊區段標記。對收回假設不適用的 1995 年後測試，`recovery_pct` 為 −1。各窗口的分母是上月最後一日淨值，第一段則為 1。起始日期為收益計入的第一個交易日。各月仍持有原有組合，未計新投資者額外入場或離場費。約定的日曆年期和整段回測按相隔日數換算略有不同。
