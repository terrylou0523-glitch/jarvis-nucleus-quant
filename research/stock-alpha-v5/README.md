# 個股超額回報 V5

[先前登記的規格](../../docs/stock-alpha-protocol-v5.md) 固定四項驗證。此版本保存 2015–2022 年首兩段結果及開啟其餘月份前的運算程式、數據摘要雜湊。以 2022 年 12 月持有期的沽出開市為第一輪資料截止，較長事件視窗只計當時已完結者。鎖定程式後在相同規則下運算完整樣本。封存指研究程序分段，歷史市場並非真正未知。先前舊策略曾涵蓋相近年份。

- 身份核對見 [例外記錄](roster_qa.md)。13F 用兩份申報人的證券對照核實，遇四筆衝突剔除，亦要求報告季末屬同一次成分期。財報主分析只用有明確 CIK 的原始映射。
- 歷史季度 EPS 屬探索資料，兩份記錄相隔 25 至 35 天，取最接近 30 天，同距離取較早一份。當期本季可配對前期下季，財季結束日相同，最新記錄須在訊號前十日內。兩個資料日必須能對應獨立的原始上傳紀錄，早一筆須在後一筆觀察日前已上傳，較晚的一筆亦須在訊號日前上傳。保守剔除基準前 30 天至訊號日間拆合股。缺逐行會計口徑、幣種及逐行版本核證，主檢驗固定 p=1。中間無訊號的月份持現金，SPY 計同期全程，首尾以有效月份為界。強弱差只用有效月份。
- 外部早期資料只作背景。已事先指定的兩項為 REV6 及 French 49 行業。另查 IndMom、DelBreadth 與發表後表現。DelBreadth 的申報時間不可靠，排除於可交易證據。
- 補充診斷包括擴大可核對歷史 CIK、只用直接披露的盈利、同一可評分母體、回溯預測偏差、強組和弱組各自相對母體的回報、按年剔除及同月中位數。這些只查結果敏感度。既定門檻和策略不變。

## 結果摘要

2026 年 12 月 14 日。四項均未通過預設門檻。各自的強組只做多，按月整組等權重買，未用槓桿。扣成本指單邊 10 個基點，壓力測試 25 個基點。SPY 持有期含股息，不扣交易費用。年度數字是該年實際期間複合回報，2026 年為部分年度。觀察值均以美元計。

|因素|全期每月強弱差，百分點|全期淨年化|最後一段淨年化|壓力年化|同期 SPY|Holm p|
|---|---:|---:|---:|---:|---:|---:|
|機構持股廣度|+0.229|10.93%|19.35%|15.13%|22.00%|0.618|
|盈利加速|+0.131|12.03%|16.13%|12.03%|22.00%|0.618|
|行業輪動|−0.762|4.17%|−5.02%|−8.38%|22.00%|1.000|
|預測修訂代理，探索|+0.025|7.38%|15.90%|12.33%|21.17%|預設 1|

前三行為 2015 年 1 月至 2026 年 7 月的 139 個月，最後一段是 2023 年起的 43 個月。EPS 代理全期由 2021 年 6 月至 2026 年 2 月，57 個月中獲 49 個有效月份。最後一段 38 個月中有 33 個有效月份，不能用來認證 20% 目標。前兩段及最後一段都需至少 30 個有效月份。無適用數據等於未能驗證，不能判定經濟機制不存在。

按當時標普 500 名單檢查 70,060 個股月，59,783 合格，佔 85.33%。價格資料以後來仍在指數的代號最齊全，離開或改名代號覆蓋率只有 37.62%，倖存者偏差未消除。未能推論全美股。所有結果均為歷史研究，沒有更改正式交易程式、發出指令或啟用排程。

- 機構廣度通過 9/12 個年份，但 2019–22 為負。最後一段原始月差 +0.668 個百分點，控制後 −0.082。新入強組持有 63 日平均落後 SPY 0.46 個百分點。13F 無法量度實時交易金額。
- 盈利加速三段皆正，但只在 7/12 個年份為正。補回有歷史申報證據的舊成分股，最後一段月差由 +0.067 變成 −0.080 個百分點。
- 行業輪動的最後一段月差為 −2.434 個百分點。這次結果不構成改為反向策略的獨立證據。
- 由首次進入強組計算的 5、21、63 日窗口會重疊。另作事後描述，持續入選定義為連續兩個月在強組，機構廣度持續組 63 日相對 SPY 於三段依次為 −0.01、−0.16、+1.00 個百分點。持續組可多次計入同一股票，13F 可能是同一份季報。沒有加入正式檢驗。

## 讀取與重現

GitHub 只保存程式、彙總表、來源說明及核對紀錄。私用 ZIP 內另有完整離線計算輸入。請使用 Python 3.12 及一般 Linux 環境，在解壓後的資料夾中操作。計算使用小數回報。所有程式均應保留 Python 的 assert 檢查。sha256sum 用於同一環境的逐位元檢查，其他版本或數值程式庫可能有細微差異。

```sh
python -m pip install -r requirements.txt
bash replay.sh
```

- initial.csv.gz 及 final.csv.gz 為含預熱月的個股訊號和回報面板，不包含每日原始行情。replay.sh 從兩份面板重算。reconcile.py 用獨立實作核對每月分組、回歸、交易成本、事件、覆蓋、信賴區間、Holm 及通關結論。spot_prices.py 以本地每日價格另作逐筆核對，記錄見 spot_checked.txt。
- initial 及 results 目錄依次保存首兩段和全段。summary.csv 的 pass_gate 為重複性及相對回報檢驗，pass_target 另查最後完整 43 個月扣兩種成本後的年化目標。segments.csv 的 span 為首尾曆月跨度，n 為有效月份，mdd 只計調倉時點。monthly.csv 的 spread 是兩組毛回報差，top_net 是強組扣費回報，base_net 是該因子有效母體相同成本的等權回報。機構及財報控制行業，輪動不控制行業。
- events.csv 是事前指定新入事件，continued.csv 是事後持續入組診斷。robustness.csv 的 common_3、common_4 為同一股票樣本，expanded 加入有日期證據的舊成分，direct 要求四個利潤直接申報，backfilled 故意放寬上傳時間以量度偏差，不能交易。rank_ic 是月內排序與下月回報的 Spearman 相關再跨月平均。omit_year.csv 逐年剔除。以上附加驗證不參與挑選模型。
- external.csv 用另一段歷史的公開組合。外部資料的來源、公式與限制見 external/bundle/README.md。部分資料重疊，等權及市值加權不算兩個獨立樣本。歷史高低回報差不等於資金帳戶回報。
- 2026 年 12 月 14 日首次前瞻快照在 forward，503 個代號中有 438 個本季及 433 個下季通過基本檢查。尚未有第二份資料。見 forward/README.md 與 7 個測試。此快照只供個人研究，不會觸發下單。
- 如要重建指定版本報告，另安裝 WeasyPrint 70 及 Noto CJK 字體，執行 python report.py。文字及數字只適用於這個凍結版本。

## 來源及完整重建

1. [歷史名單](https://github.com/fja05680/sp500/tree/a2430f2af0c79ddf0748e91de11bdeb1616ab5a7) 的授權見私用包的 LICENSE。[公司識別碼](https://github.com/datasets/s-and-p-500-companies/blob/master/data/constituents.csv) 保存為 list.csv。python universe.py 可重建合併表，只採用識別碼，行業由當時價格估算。
2. 私用包內的 accel、extra 及 flow 分別含 SEC 原始季度數字摘錄、舊成分核實證據及匿名化機構持有人統計。各自 README.md 列出重建步驟。更新 SEC 資料應以有效的 SEC_USER_AGENT 按官方要求限速。原始機構持倉未隨包分發。
3. 在 eps 執行 python panel.py 下載固定的 [歷史共識鏡像](https://huggingface.co/datasets/siddharthmb/stocks-earnings-eps_estimate/tree/ca2ee315ce1cf7f9743cb36b7e849e031a084b0a)，再執行 python dated.py。返回上層執行 python revised.py。來源為 [post-no-preference/earnings](https://www.dolthub.com/repositories/post-no-preference/earnings)，按照 [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/) 使用。由它衍生的日期對照、固定財季比率及 EPS 匯總數據沿用相同授權。已篩選報表、排除拆股及計算變化率。提交日期吻合無法保證所有鏡像數字從未被修正。
4. 另安裝 httpx 與 yfinance 1.8.0。python prices.py 取得 Yahoo Finance 美國市場含息價格，python sectors.py 取得行業 ETF 及 [Kenneth French 49 行業月回報](https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/data_library.html)。價格及其他供應商資料日後可能更新，核對 price_files.sha256 及 price_log.json。若需要從原檔重建行業月差，先在工作副本移走 french.csv。external/bundle/extract.py 使用 DuckDB 提取 [Open Source Asset Pricing](https://www.openassetpricing.com/data/) 早期組合。
5. 做完整重建前保留原始私用包，在工作副本執行 python panel.py initial 及 python panel.py final，然後 bash replay.sh 和 python spot_prices.py .。來源變更後應視為另一個研究版本並重新驗證。未經授權勿轉發供應商原始數據。
