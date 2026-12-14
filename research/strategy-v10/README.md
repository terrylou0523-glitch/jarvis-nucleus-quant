# 第十輪執行、轉用及風險檢驗

[第十輪規格](../../docs/strategy-protocol-v10.md) · [資料處理補充](../../docs/strategy-protocol-v10-data.md) · [結果及限制](../../docs/strategy-results-v10.md)

S90 是本輪預先指定的唯一版本。A 和 B 代表下一個交易日及再下一日的收市，S 代表兩者初始資本各半、不交叉再平衡。100 與 90 表示使用原股票目標的百分比。每單邊收費以基點列示，買賣按實際交易額計算。輸出比率 0.20 表示 20%。所有紀錄均為歷史模擬，沒有讀取券商帳戶或發出交易指示。

## 無網絡覆核

從本目錄用 Python 3.12 和 [依賴](requirements.txt)，設定第八輪共用計算模組。第一個命令不需要重抓行情。完整重建需要另備上游原始檔。

```sh
export PYTHONPATH=py:../strategy-v8-9/py:../strategy-v8-9/settlement
python py/summary10.py
python -m pytest -q py/test_v10.py
```

- [查核](py/summary10.py) 用每天的組合淨值重新計算 103 條走勢的年度回報、年化、完整三年窗口及分帳合併。組合最高回撤同時計算每日收市交易前後，故僅用收市淨值的結果可能較低。[第二套單位數核算](py/recount.py) 獨立由排名構造名單、用股數記帳及求根法計費，對照 42 組每日淨值。[兩批明細](out/replay.csv) 的成本欄是由一元本金開始累計的美元，含結算費用。每股貢獻為交易費用前，已計收購換現扣費。抽走股票時留下原有空位，不重排。
- [歷史](out/history) 先測兩段各自開局，再看連續軌跡。早期以 lost、partial、flat 區分未核實終值回收 0%、70%、100%。[當時標普](out/sp500)及[已公開基金持倉](out/vanguard)的 linked 為整段，recent 由 2025 年重新開局，limited 為未補齊早期退市及若干舊行情的敏感度版本。每個目錄含高低成本、對照、年度、發出名單、逐日模擬淨值、缺價和配對抽樣。最末名單是當時未確知後續交易能否成交的目標。月中已退市的股票不能當作今天可交易的標的。
- [來源摘要](inputs.json) 按先後排列、缺值及資料型別鎖定本機陣列。使用供應商後來修訂過的資料可能無法逐位重現。原始第三方個股行情及整份機構持股沒有封裝。查核軌跡包括 [29 份 SEC 文件](out/reports.csv)、[季末對價](out/quarter_checks.csv)、[修復](out/repair.csv)、[篩選](out/screen_summary.csv)、[終止報價證據](terms.csv)。reports 的 linked 是補回八個未能直接連結的識別碼之前的數字。修復表的 added 是資料格，包含非成分期，不可當作加入成分股的數目。

## 用原始輸入重建

1. 先完成[第六輪](../strategy-v6/README.md)的日線、資料來源及股種表，[第八輪](../strategy-v8-9/README.md)的每日檔、訊號、指數、短債和[公司交易](../strategy-v8-9/settlement/README.md)，並備妥第五輪公佈持倉的當季代號對照。目錄均以本目錄為基準。到期未能核實的資料應保持缺漏。使用者須自備所需的資料權限，不應用今天的成分股名單補入舊月份。
2. 執行 `python py/history10.py` 以相同的原始 ML12J 名單計算六個組合。A100 的高成本日淨值須逐日符合第八輪會計修訂的原版。
3. 依次執行 sources 下的 seed.py、nport.py、registrar.py、downloads.py、dolt.py、rawroster.py、crosscheck.py。連接 SEC 使用環境變數 SEC_USER_AGENT 設定聯絡方式。基金代碼固定為 S000002848。季報按歷史文件編號及指紋讀取。價格輔助來自 Yahoo Finance 及 [DoltHub](https://www.dolthub.com/repositories/post-no-preference/stocks)，其中補漏的 SQL 另存。按政策控制頻率，勿以原始季報金額代替欠缺的交易日報價。
4. 執行 `python py/prep10.py`。在 in 下準備與第八輪[對價核算](../strategy-v8-9/settlement/README.md)相同的 tape.parquet、others.parquet 和兩個當月代號對照 tickers.csv.gz、competition.parquet。後兩個輸入的欄位分別是 PERMNO、date、TICKER 及 id、d、ticker，日期為 YYYYMMDD 整數。執行 `python sources/map10.py` 和 `python py/patch10.py`，以逐時可辨認的永久編號比對日回報，再以同一重疊日接合。2025 年起沿用先前市場資料。跨月只使用上一月利率，2026 年 12 月為 11 月最後已知 13 週利率除以 252。
5. 執行 `python py/transfer.py` 保存每個月的資格、缺值及到期證券。已附上 14 宗終值與來源。要重新產生須備妥第六輪 mergers/download.csv 並執行 `python py/collect_terms.py`，用取得股份後可用的收市價換算。僅在解鎖之前已有證據才採用。最後執行 `python py/transfer.py --settled`、`python py/recount.py`、`python py/provenance10.py` 和上述無網絡覆核。收市結算未計稅、匯兑、零股限制或資金實際到帳時差。
