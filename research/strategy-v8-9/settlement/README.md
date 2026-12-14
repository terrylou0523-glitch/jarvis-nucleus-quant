# 由公開交易條款重建收購與終止日估值

[事前訂明的會計規則 10d8150](../../../docs/strategy-settlements-v8-9.md) · [結果及限制](../../../docs/strategy-payout-results.md) · [原來的兩輪檢驗](../README.md)

* [roster.csv](roster.csv) 來自兩輪完整期間交易及例外檔。列出每次在最後有報價時的策略狀態，包含 10 個版本的重疊持倉。相同證券以相同 12 字摘要表示。[register.csv](register.csv) 為 145 個不同證券的條款、資訊時間、解鎖時間、每元帳面價值的估計回收倍數及交叉核對值。[evidence.csv](evidence.csv) 用 security 連到 161 份 SEC 文件、提交日期、下載位元組數與 SHA-256。晚於解鎖才能證實的條款不會套用。公司申報、交易所摘牌通告、收購要約及後續財務報表按公司、交割事件及股份類別查核。兩宗資料不足已標為 incomplete。
* SEC EDGAR 以[季度索引](https://www.sec.gov/Archives/edgar/full-index/)找停止交易前後的文件。公司識別參考 [Wenzhi Ding 對照表](https://github.com/Wenzhi-Ding/Std_Security_Code/tree/12b63105f8b5715986e8a098bec8f2a4e1e9a7f2)、[McGill FIAM](https://www.kaggle.com/datasets/minhthonglai/mcgill-fiam-asset-management-hackathon) 及[另一組股票代號](https://www.kaggle.com/datasets/xiaozhouchen/fin4719-behavioral-finance)。對應股份名稱、股種及時間須另查文件。後來識別的公司只用於被動收款。
* 原日線其餘類別只用於估值，例如存託憑證，以及 Actavis 和 Endo 移冊後的延續普通股，不能事後加入排名。最後可成交收市價乘以入帳後其餘有效日回報的連乘作分母，分子為固定支付加換股數乘承接股票首個可用未調整收市價。Virgin Media 有兩種股份，Livongo 包括特別息。估值日至解鎖日持現金且無利息。每次解鎖再扣單邊成本。附帶選擇或分攤的方案在 note 標明，不以事後較高者為準。Columbia Energy 按 70% 現金、30% 股票，未計 SAILS。Florida Progress 只計基本的 54 美元，未計或有價值。Unitrode 的 20 日高低價均值 86.9515625 美元按 TXN 歷史拆股還原，38.60 除以均值後低於 0.5023，按下限。Periphonics 按過去十個收市價和 29.23 美元門檻同樣取下限 0.62。較早交易部分依賴條款與單一餘下登記持有人、公司改名或換股掛牌的相互印證。這些估計不等同實際券商交收明細。
* [Bessembinder 2024 全期報酬表](https://wpcarey.asu.edu/sites/default/files/2024-07/CRSPCompoundRets.CommonStocks.xlsx) 檔案 SHA-256 為 `66ea1ebe5386bbab22426c3e3ee3b0dfdf7d37ad37a53488ba766f0e25a0d5b7`。公司與股種須吻合，最後日期須相同，起始日須為日線首筆起 0 至 6 日內，才以一加全期累計回報除以日線連乘估計差額。兩份研究部分依賴相同來源，此項屬數據核對。它不具有當時可交易的資訊時間，也不作報酬輸入，只有 academic_check 敏感度列特意代入。研究表按日線之前已上市或在 2023 年之後停止交易的證券多數不能配對。
* 只在主測已決定要撇銷的當日替換該筆收款。不變更交易、取得資訊時間、凍結次數或可買股份。兩套帳本分別用報酬加付款倍數，及直接計股數和付款。results 的 turnover 與 fees 只列市場調倉，解鎖費已在收款扣除並另載 accounts。日期、訊號、證券對照與主測相同，原有業績不覆蓋。
* 在父目錄執行。估值重算需要原始日線，不再發佈日行情或整份研究人員的資料。用預先計算的事件表執行組合模擬則只需父目錄的普通股日線及排名等既有材料。先執行 replay 產出 out，再執行所有測試。

~~~sh
export PYTHONPATH=py OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
python settlement/valuation.py
python settlement/replay.py
python -m pytest -q py/test_engine.py settlement/test_settlement.py
~~~

out 內分別以 v8 與 v9 結尾。results 列出所有期間、交易費及未核實餘額假設。annual、payments、regimes、contribution 和 equity 為按年、收款、牛熊、證券貢獻及連續期每日淨值。inference 為同期市場的區塊重抽。sensitivity 是額外壓力測試。annual、淨值、重抽、核對及各壓測均以未核實七成回收的情景為中心。第八輪所有支付均有對應資料。
