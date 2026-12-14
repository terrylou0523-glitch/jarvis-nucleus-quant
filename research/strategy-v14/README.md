# 第十四輪｜不同市值範圍的個股升勢

[預先登記](../../docs/strategy-protocol-v14.md) · [結果](../../docs/strategy-results-v14.md) · [條款](manual.csv) · [證據](evidence.csv) · [十二組檢驗](out/decision.csv)

使用 Python 3.12、pandas、NumPy 和 pytest。下列離線檢查只讀此目錄，核對 108 條策略及 18 條基準的日曆、淨值、窗口、成本和申報時點。

~~~sh
python py/review14.py
python -m pytest -q py/test_v14.py
~~~

完整重建沿用[第十三輪的市場、價格及文件鏈接](../strategy-v13/README.md)，需另備獲授權的原始歷史價格、股票代號對照、公司鏈接、SEC 公告和前幾輪的結算資料。使用 TAPE、OTHER_TYPES、V8_HOME、V10_HOME、V11_HOME、V12_HOME、V13_HOME 指向對應輸入。下列常規重算沿用已查核的條款和來源，並以原始報價換算。

~~~sh
mkdir -p in out
export PYTHONPATH=py:public:../strategy-v13/py:../strategy-v13/public:../strategy-v12/py:../strategy-v12/sources:../strategy-v11/py:../strategy-v10/py:../strategy-v8-9/py:../strategy-v8-9/settlement
python py/size14.py
python public/payments14.py
python py/orders14.py
python py/evaluate14.py
python py/rebuild14.py
~~~

若要重建首次文件檢索，在副本中先移開 additional.csv，按順序執行 orders14、public/identify14、public/download14、public/match14。初次文件以 8-K 收購項目選擇，後續人工查核的多份公告見 evidence.csv，重新計價用 manual.csv。外部檢查比較起點差四日以內且有外部值的兩個回收倍數，輸出相對差。calendar_recheck.csv 是顯示日期修訂當時保存的前後比較，保留原有記錄。

各目錄的 linked、first、later 都由現金開始。每百萬元的 25 基點單邊交易成本為 2,500。equity 為日末成本後淨值，年化用實際日數除 365.2425。最大回撤另計扣費前的高位。orders 是實際觸發的模擬換倉紀錄，coverage 包含未換倉月份。排名用永久證券編號去識別化，無原始行情檔案。
