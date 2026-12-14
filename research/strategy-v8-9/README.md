# Jarvis 第八及第九輪研究

[美股普通股與財務訊號 44d99fe](../../docs/strategy-protocol-v8.md) · [每日風險與動態權重 034715f](../../docs/strategy-protocol-v9.md)

這是歷史研究，不會接觸用戶帳戶或發出交易指令。兩輪用同一套日線、執行和驗收方法。只在 1994 年或以前調整，鎖定個股歷史檢驗期前的計算方法、原始資料指紋及每組一個版本。CSV 比率以小數儲存，0.20 表示 20%。代號在各輪之內使用。首字母為選股組，第二位 L 為最大 500 隻、U 為第八輪最大 1,500 隻或第九輪最大 2,500 隻。兩位數字是持倉數，最後為牛熊方式，N 代表全程使用選股組，不參加入圍。

| 版本 | 訓練 | 截至 1994 年底鎖定 |
|---|---|---|
| 第八輪 | [逐年選擇](out/training/choices.csv) · [向前表現](out/training/walk.csv) · [其他歷史測試](out/training/history.csv) | [ML12J、PL12J、RL12J、EL06J、FL12J](out/training/decisions.json) |
| 第九輪 | [逐年選擇](out/training9/choices.csv) · [向前表現](out/training9/walk.csv) · [其他歷史測試](out/training9/history.csv) · [每月動態權重](out/training9/weights.csv) | [EL06K、AU06D、RU12K、DU06D、ZU06D](out/training9/decisions.json) |

## 資料與時間戳

* [美股日線](https://www.kaggle.com/datasets/meliodaz/crsp-with-mkt-ret-68-24) v1。壓縮 ZIP 內 crsp_data_dump_daily.csv 的 Deflate 段 SHA-256 為 `126a22f7ca29ee09bc4366a16643077dbcadded45c3940ac0652b2c1ef1e8f08`。原大小 5,263,006,843 位元組，CRC32 為十進制 62,862,978。轉換後 69,259,438 筆、25,782 個永久證券編號，14,347 個交易日。股票 10、11，交易所 1、2、3。該檔由第三方重新整理，無個別退市對價欄，負價格為報價中點。交叉對照[同一發佈者另一份日線](https://www.kaggle.com/datasets/meliodaz/daily-crsp-df)內 daily_df_crps_dump.parquet（SHA-256 `d7aac68fffd5550262ba602ce60549cfe24d3e55e3f9007aa2aa8165c6df0d05`）。兩者 68,879,302 個有效日回報以六位小數、證券號及日期建立每日校驗，全部相符。空行數有差別。[年度核對](out/provider_check.csv) 無法排除兩份檔的共同錯誤。
* [Chen 及 Zimmermann 的 Open Source Asset Pricing](https://huggingface.co/datasets/OpenSourceAP/CrossSection/tree/dd1054254c4501776432caa6d7ce5ecd9586f6a9) 2026.10 原值表 Firm Level Characteristics/Predictors.parquet 與 SignalDoc.csv。[訊號來源程式](https://github.com/OpenSourceAP/CrossSection/tree/9f053398c4995651d822e90d81526d0644c6f3e5/Signals/pyCode) 以研究隊公布版本為準。對齊欄位日期加安全滯後，不代表擁有當月原始資料庫快照。部分因子原研究出版晚於模擬日期，屬研究方向的先驗選擇偏差。季度 roaq 的按年變化是資產盈利能力改善，和盈利金額的二階差分不同。
* [Fama–French 日因子庫](https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/F-F_Research_Data_Factors_daily_CSV.zip) 當期來源為 202610 版。以完整上月平均每日 RF 近似現金回報。^GSPC、SPY 及 QQQ 來自 Yahoo Finance 日線。指數用收市，基金用含息調整收市，未滿整個比較期間不補數。US 為來源的 vwretd 美股市值加權總回報，不扣成本。第一個交易日收市建倉，當日之前的回報不計入。日曆天 365.2425 基準，年化用首末收市相隔日數。
* 軟件使用獲授權的本機輸入。Git 只保存計算程序、組合表現及摘要。[簽章](out/lock.json) 涵蓋程式、表格及日線分區排序後的值和空缺。交易及貢獻表使用證券號的固定摘要，僅供查核集中度。資料供應商可能修訂舊值，不應覆蓋既有測試再挑表現最好的版本。

## 重算次序

在本目錄使用 Python 3.12，安裝 requirements.txt。放入上列獲許可資料，將日線 CSV 壓縮為 in/us-daily.csv.gz，特徵檔名為 in/predictors.parquet、in/SignalDoc.csv，日因子 ZIP 為 in/ff.dat。歷史指數檔可用 indices.py 取得。需要相同版本才能通過鎖定核對。交叉核對檔只供 audit.py 使用。

```sh
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
python -m pytest -q py/test_engine.py
python py/indices.py
python py/convert.py in/us-daily.csv.gz in/tape.parquet
python py/partition.py
python py/audit.py in/tape.parquet in/daily_df_crps_dump.parquet
python py/screen.py 1970 1994
python py/adaptive.py 1980 1994
python py/train.py 8
python py/train.py 9
python py/verify.py
python py/hindsight.py
python py/freeze.py
python py/screen.py 1995 2024
python py/screen.py 1995 2024 1
python py/adaptive.py 1995 2024
python py/adaptive.py 1995 2024 1
python py/evaluate.py 8
python py/evaluate.py 9
```

兩輪每個開局以一元現金起步。1995 至 2005、2006 至 2024 分開，另計 1995 至 2024 不重置的連續淨值。每個月從整個橫截面形成排名，按最大目標數的兩倍保存候選，排名完成後才縮小交易記帳矩陣。能在終值壓測下存活亦不表示退市回報完整。逐日回報以實際持倉計算，收市轉換日的持倉回報及費用計入轉換前狀態。延後成交及移除最大單一貢獻者均沿用原有日程，空位留短債。貢獻為累積毛損益，另計現金利息及費用。獨立檢查以相同排名另作持倉選擇及股數淨值計算，費用用 Brent 求根法。完整三年窗口相互重疊。配對區塊重抽使用固定種子及 63 日區塊，50,000 次。單尾檢驗以對數年化差距中心化，列出 60、100、120 及 160 個比較的 Bonferroni 調整。

## 檢驗結果

[結果解讀](../../docs/strategy-results-v8-9.md) · [第八輪](out/validation8) · [第九輪](out/validation9) · [進一步核對終值](../../docs/strategy-settlements-v8-9.md)

test 為 1995–2005 年，transfer 為 2006–24 年，linked 為 1995–2024 連續期。grid 含所有成本和對照，annual 為逐年，recoveries 為三種撇銷情境，consistency 為年度穩定度，sensitivity 為入圍版本的其他壓力測試。另有每筆調倉、異常、分狀態貢獻、持股毛利、逐日淨值、獨立重算誤差與區塊重抽。gates 保留原判定，未因其後調查覆蓋。

[收購付款重算](../../docs/strategy-payout-results.md) · [逐項文件、計價及驗證方式](settlement/README.md)
