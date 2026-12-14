# 早期基金持倉重驗

[預先規格](../../docs/strategy-protocol-v12.md) · [結論與口徑](../../docs/strategy-results-v12.md)

以第十一輪模型 C06-50 作唯一判定對象。其餘十一組同時保留。vintage 是主要重驗，strict 只用誤差容許內的當期價格，edge 測未分項持股影響。chain 接入第十一輪 2020 年起的當時名單。所有回報均為小數，0.20 代表 20%。[結果總表](out/summary.csv)包含全部 260 條路徑。

### 不用供應商資料的核對

在本目錄以 Python 3.12、pandas 及 NumPy 跑第一條程式。測試另需 SciPy、DuckDB、pytest 及相鄰版本的公開程式。

~~~sh
export PYTHONPATH="py:sources:../strategy-v11/py:../strategy-v10/py:../strategy-v8-9/py:../strategy-v8-9/settlement"
python py/review12.py
python -m pytest -q py/test_v12.py
~~~

### 全量重播

1. 還原[第八輪](../strategy-v8-9/README.md)、[對價底稿](../strategy-v8-9/settlement/README.md)、[第十輪](../strategy-v10/README.md)與[第十一輪](../strategy-v11/README.md)原始輸入。這些程式使用 TAPE、OTHER_TYPES、COMPETITION、ISSUER_DIR 指向普通股與其他類別日檔、McGill 月末核對表和發行人鏈結。預設查找相鄰研究目錄，可設 V8_HOME、V10_HOME、V11_HOME。[輸入指紋](inputs.json)供核對。報價、完整供應商對照表、SEC 申報全文不隨附。
2. 建立 in 及 out 目錄，另需 httpx、lxml、yfinance、rapidfuzz。執行 sources/capture.py、sources/extract12.py 及 sources/fetch_vti.py。前兩者依據歷史 36405.json 查找美國 SEC 報告和持股表格。2004 年與 2005 年部分季度每基金分開申報，取第 85 號總市場基金。用完整普通股表、總額、公司名稱及持股確認。2019 年第一季用附表，2007 年第二季採完整修訂版的較遲日期。每次下載間隔至少 1 秒，若 SEC 回覆 429 或 403 立即停止。基金申報值按千美元處理，僅確認名單。VTI 採用含息價，與第十輪共同的 2,518 個交易日含息回報最大絕對差小於 0.000002。
3. 執行 sources/pairs12.py、sources/reconcile12.py、sources/apply12.py。以報告末交易日的證券名、股種、發行人、歷史期限、基金持股比例及每股價核實。嚴格誤差是 1.5 美仙、價格 0.05% 或每股分攤原表 510 美元四捨五入容許額之中較大的一個。其餘由同一證券跨期一致性及 [83 個人工核對項目](reviewed.csv)處理。跨期只用於識別證券。新舊同名公司不可拼接。主測每月皆從已公開的 500 股重新開始，資料缺失不補位。可檢視 [3 萬筆配對](out/mapping.csv.gz)，對照表不包括原始價格或供應商證券號碼。公司辨認及估值日價格可能仍有誤差。
4. 執行 py/vintage.py、py/evaluate12.py、py/chain.py。沿用第十一輪已鎖定的模擬、獨立持股數計算及公司文件估值。新增 [8 份文件](evidence.csv) 覆核六宗收購，依 [對價登記](additional.csv) 重播。sources/payout12.py 展示條款換算，重新編表需要將第十一輪 sources/filing.py 所生成的文件指紋放在 releases/docs。最後執行離線測試。整個過程不讀取券商帳戶，不提交交易。
