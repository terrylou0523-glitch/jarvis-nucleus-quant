# Quarterly earnings acceleration from EDGAR

This panel uses explicit ticker-to-CIK links in the supplied universe. Missing CIKs are excluded even if their historical tickers have current SEC matches, because tickers get reused. Separate share classes may share an issuer. This approach leaves substantial survivorship risk for past constituents. The file does not control for index entry, exit, tradability, or returns.

For a local rerun from the saved raw extract, place the files in one directory and run these commands there.

```sh
python restore.py
python quarters.py
python verify.py
```

To refresh from SEC Company Facts, run `python fetch.py universe.csv` in a fresh directory with the scripts and universe. The script requests at most one URL per 350 milliseconds. Use an appropriate research identity and contact in the User-Agent. Cached files are reused. Retrieval dates, source URLs and hashes of uncompressed original JSON are available in `quarters.csv.metadata.json`. The retained extract contains only US GAAP NetIncomeLoss in USD and EarningsPerShareDiluted in USD per share, including comparative and amended 10-Q and 10-K facts ending since January 2011 through a filing cutoff of December 11, 2026. Later SEC database changes may affect a fresh download.

Only the initial 10-Q and 10-K reports available in that snapshot count in the analysis. The observation date is `filed`. Use only after this date. When two quarters are filed on one day, the more recent quarter end wins. Keep rows with missing values when joining the latest report to a trade date to avoid silently carrying stale signals forward. External maximum-age checks still matter when both tags are absent.

Direct quarters span 75 to 105 days. If a standalone Q4 is unavailable, net income is annual net income less previously reported nine-month net income, requiring matching fiscal year and start. This difference may include restatements. EPS is reported only if standalone and may be affected by share splits. Matching original same-quarter net income from 350 to 380 days earlier avoids per-share adjustments. YoY growth requires positive income in both periods. Acceleration is that decimal growth less the preceding fiscal quarter's YoY growth, with 75 to 105 days between quarter ends. A small prior-year profit can produce a large ratio. Negative and zero income are excluded from growth. This restricts interpretation to the covered profitable subset. The script uses no future SEC frames and no prices.

Quarter rows begin in 2012. The four truncated-history comparisons include 2011 warmup and verify that removing later filings leaves all earlier rows unchanged. They cannot establish complete vintage coverage or reveal SEC corrections to the same accession.

Running `python audit_q4.py` compares standalone Q4 income against annual less nine-month income where both are available. The check counts one row per CIK and date in the 2014 through August 18, 2026 filing sample. Its purpose is to gauge possible discrepancies in estimated Q4 values. Companies reporting both can differ from those reporting only annual results.
