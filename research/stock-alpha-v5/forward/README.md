# 每股盈利預測前瞻研究

使用 Python 3.11 或更新版本。離線核對及測試只用標準程式庫。附帶首份個人研究用基準檔，來源為 Yahoo Finance 的 earningsTrend。503 個代號各有本季及下季一列，按實際擷取 UTC 時間凍結。供應商提供的 7、30、60、90 日回溯值僅可供觀察。香港時間跨午夜亦按 UTC 日計算。

```sh
python -m unittest
python compare_eps.py snapshot.csv
```

取得第二份資料須上網。安裝 yfinance 1.8.0，準備當天完整成分表，CSV 要有 Symbol 欄。使用新檔名，每次同時保留同名 JSON 雜湊檔。可於 2027 年 1 月 8 日至 18 日擷取與首份基準相隔 25–35 日的資料，目標日為 1 月 13 日。這只可核對配對過程。正式月度研究須另於每個交易月末收市前完成整份擷取，並使用當時已知的成分、價格與交易日曆。

```sh
python -m pip install yfinance==1.8.0
python snapshot.py universe.csv latest.csv
python compare_eps.py latest.csv snapshot.csv --certificates coverage.csv --output result.csv
```

可將多份較早 CSV 一併放在 latest.csv 之後。每個代號只取最新檔本季。配對只看當日及基準當時的共識，限定相同財季結束日、USD、相同 GAAP 或非 GAAP 口徑、正數 EPS、每次最少五名分析員。舊檔可為當時下季。額外品質檢查要求季末距擷取日為 0–100 日，下季為 0–200 日，超出範圍保留紀錄但不計算。25–35 日中選最接近 30 日的合格配對，同距離取較早擷取的一份。

須於最新擷取前在同一 UTC 日以完整、可信的企業行動資料核對股票身分與拆股合股。每個代號於 coverage.csv 填一列，from_date 和 through_date 用 YYYY-MM-DD。覆蓋期須由基準日期前 30 日或更早起至擷取當日，緩衝期用以排除調整滯後。verified_at_utc 填實際 UTC 核實時間，格式如 2027-01-13T15:00:00Z。source 填可追溯來源。只在整段已確認無拆合股時填 split_free 為 yes。若同一代號曾轉換公司、未能核實或有拆合股，留空或填 no。程式檢查申報時段與欄位，無法代替對來源真確性的核實。缺少證明時不輸出修訂率。

PAIRED 的 revision 等於新共識除以舊共識再減一，0.02 即上調 2%。其他列保留排除原因。配對結果仍須併入既定成分、價格及交易資格檢查，每月有效代號最少 50 個才作分組驗證。程式沒有交易或排程功能。請把含供應商資料的 CSV 與 JSON 留在本機。
