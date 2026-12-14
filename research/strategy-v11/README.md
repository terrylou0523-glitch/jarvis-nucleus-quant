# 月中離場和趨勢品質測試

[事前規則](../../docs/strategy-protocol-v11.md) · [結果與限制](../../docs/strategy-results-v11.md)

所有資料以美元模擬，收益、跌幅、權重及差額以小數記錄。沒有連接券商。M / C 分別是三期動量及九十個收市價的回歸趨勢。06 / 12 為最多持股數。後綴 00、50、100 為不檢查個股均線或檢查的交易日數。只有 M06-50 和 C06-50 是事前入圍者。由空倉開始計算各段，因此不同分段不可直接拼接。

## 不需報價的覆核

在本目錄，使用 Python 3.12、pandas、NumPy、SciPy、DuckDB 及 pytest。覆核輸出時只需要 pandas 及 NumPy。

```sh
export PYTHONPATH="py:../strategy-v10/py:../strategy-v8-9/py:../strategy-v8-9/settlement"
python py/review11.py
python -m pytest -q py/test_v11.py
```

- `out/summary.csv` 從 295 條已公開曲線重算。各目錄的 `*_annual.csv` 是單年度回報，2026 年非完整年。`*_grid.csv` 報告各模型與基準。跌幅包括調倉費前、費後兩個時點，可能略大於只取每天收市淨值的跌幅。
- `*_checks.csv` 比較不設離場、延遲、零息、最大貢獻股以短債代替。保留原交易意向，避免在壓力測試中重新優選。過往最佳年份按相對基準的年度百分點差識別，剔除後兩欄是其餘年份的累計回報。最大貢獻股按持有時對原本金的美元損益識別。
- `*_orders.csv` 和 `*_exits.csv` 為每邊 25 基點的交易記錄。後者比較提前離場後至下個月交易日收市的短債及股票總回報，未計單項反事實交易成本。實際策略淨影響用 00 對照。無可觀察下次交易或中途停牌時該筆不納入短期比較。股價急跌不假設可按均線成交。
- `*_resampling.csv` 將基準及策略同日配對、以連續 63 日環形區塊抽 50,000 次，使用第八輪推論程式。178 次校正涵蓋第六、八、九、十和十一輪主要規格，未能涵蓋所有資料及研究選擇。`out/decision.csv` 列出回報與風險檢查。此表不能自動切換主策略。

## 原始報價重播

從 [第十輪](../strategy-v10/README.md) 還原其報價、實際持倉、公開日及 [第八輪](../strategy-v8-9/README.md) 的逐年日報價及排名快取。`V6_HOME`、`V8_HOME` 和 `V10_HOME` 預設各研究目錄。大檔及供應商逐筆報價沒有隨附。另見 [輸入指紋](inputs.json)。

1. [歷史名單](https://github.com/unliftedq/index-constitution/blob/e75eec239bc02b1a04e828efa34e7e078d86ea1d/history/nasdaq100.csv) 放在第六輪 discover/u_history_nasdaq100.csv.dat。另需第六輪 in/ya 的個別額外報價。[歷史更替表](https://en.wikipedia.org/wiki/Historical_components_of_the_Nasdaq-100) 和 [官方名單](https://api.nasdaq.com/api/quote/list-type/nasdaq100) 分別存為 in/Historical_components_of_the_Nasdaq-100.html、in/nasdaq.dat。名單比對需要 lxml。這些網頁會變動。KHC 採用 2026-09-14 的移出，FI 與 FISV 對應，CCEP 只接續現代同一發行人。WFM 在 2017-08-25 後剔除重複舊價。歷史更替能逐個對上並不保證所有歷史資料無誤。
2. `python py/quotes11.py` 重建訊號，歷史原始編號只在本機使用，輸出遮罩代號。其他股票池為對應報價的代號，未必是當時的交易代號。價格門檻、缺值及報價口徑見前輪。C 僅用 89 個完整相鄰回報及 90 個有效收市價。
3. `python py/exits.py` 列公司事件。沿用第八輪及第十輪對價登記，新增 [22 筆](additional.csv) 及 [24 份 SEC 原件指紋](evidence.csv)。sp500 標記為代號類通用鍵，history 按遮罩編號。文件及換股收市均要求於入帳前可得。換股以原股最後成交後買方首個有效收市估算，非實際交割價。固定凍結二十個無報價交易日或至段末，早期無法確認的對價另列三檔回收。工具 sources/filing.py 讀取 SEC 全文，sources/compose.py 描述對價計算，重製需本機對價文件與 details.csv、buyer.csv 股價資料。重播直接使用已公開對價。
4. `python py/evaluate11.py` 產生比較。`python py/rebuild11.py` 在相同報價及排名上，按持股單位、自行計算均線及 Brent 求解交易費，獨立檢查 264 條策略曲線。程式不能獨立核實原始資料正確。最後再執行離線覆核。
