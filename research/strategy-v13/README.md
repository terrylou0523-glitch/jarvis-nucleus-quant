# 第十三輪業績公布後回報

[結果](../../docs/strategy-results-v13.md) · [預先指定的方法](../../docs/strategy-protocol-v13.md) · [SEC 封存摘要](reference.json) · [補充對價](additional.csv) · [SEC 證據](evidence.csv)

在本目錄使用 Python 3.12、pandas 及 NumPy 執行以下離線覆核。無須下載報價。檢查公開淨值的年化、逐年複合、三年窗口、成本前後回撤差、成交時序及文件時間。

~~~sh
python py/review13.py
~~~

完整測試另需 SciPy、DuckDB、orjson、httpx 和 pytest。使用同一份第八至十二輪的函式。D 同時考慮消息及原有升勢，E 只用消息，M 用半年動量。08 和 16 為持股數上限，W 和 M 代表每週和每月。輸出在 out 下按 vintage、vanguard、sp500 分組。linked 是該資料集的完整期間，其他起始點獨立開局。grid 是所有模型，annual 是逐年回報，equity 是按日淨值，checks 和 resampling 僅供事前指定版本。月度橫截面及分年方向分別見 diagnostics 和 by_year。

~~~sh
export PYTHONPATH=py:public:../strategy-v12/py:../strategy-v12/sources:../strategy-v11/py:../strategy-v10/py:../strategy-v8-9/py:../strategy-v8-9/settlement
python -m pytest -q py
~~~

重建完整資料需要經授權的歷史輸入及當時版本，沿用第八至十二輪的建立流程。原始報價、公司鏈接表及大檔案未轉載。V8_HOME、V10_HOME、V11_HOME、V12_HOME 指向各輪目錄。TAPE 和 OTHER_TYPES 指向日線及其他股種的 Parquet 檔。CURRENT_TICKERS 指向當時的 [SEC 股票清單](https://www.sec.gov/files/company_tickers_exchange.json)。EDGAR_SUBMISSIONS 指向已下載的原始封存。核對 reference.json 內的 SHA-256。SEC 每日更新，相同網址未必再有相同內容。使用 SEC 前請在 public/indexprobe.py 設定可聯絡的 User-Agent，依照官方合理使用要求存取。

~~~sh
python public/edgar13.py
python public/links13.py
python public/resolve13.py
python py/events13.py
python py/monotonic.py
python public/filing13.py
python public/payout13.py
python py/trade13.py
python py/evaluate13.py
python py/rebuild13.py
python py/review13.py
~~~

public/bulk.py 可在封存仍然對應時分段下載。public/files13.py 可從指定發行人的文件挑出待核對項目，public/notices13.py 可另建公司事件索引。補充條款由人手對照公告後寫入 payout13.py。重建程式共用原始名單、合資格排名、報價及收購條款，交易決定、持股估值及解算費用分開計算。
