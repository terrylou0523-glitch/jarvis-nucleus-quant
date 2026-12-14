# SEC 13F ownership breadth, 2014 Q1 through 2026 Q2

This research input measures delayed disclosures, in reporting-manager counts. It does not measure intraday orders, dollars traded, or net subscriptions. There is no price data or alpha test in this module.

## Reproduction

Use an empty working directory containing the source files, `urls` and the frozen `sources.json` manifest. Linux dependencies are Python 3.10+, Bash, g++ with C++17 support, curl, unzip and gzip. No brokerage API, client credential or paid database is used.

Set `SEC_USER_AGENT` to your application name and a valid operator contact email per SEC fair-access guidance. Run `bash get.sh /path/to/universe.csv` in that directory with a CSV containing a `ticker` column in Yahoo-style uppercase notation. The original ticker universe file hash appears in the manifest. The pipeline works serially, caches local intermediates and deletes each downloaded ZIP after successful compaction. Download volume is roughly 3 GB. It halts if source file checksums differ. A vendor may revise historical labels, in which case compare issuer identity and dates before considering an updated source snapshot.

* `urls` lists the [SEC bulk Form 13F data sets](https://www.sec.gov/data-research/sec-markets-data/form-13f-data-sets) fetched for this run. The filing date groups changed in 2024, so a report can draw submissions from more than one archive.
* `sources.json` contains the SEC archive URLs and SHA-256 digests, and 51 original [State Street 13F](https://13f.info/manager/0000093751-state-street-corp) lookup files for 2013 Q4 to 2026 Q2. Those files provide the identifier-to-ticker lookup only. All qualifying SEC managers supply the counts.
* `flow.csv` contains one observation per qualifying ticker and report quarter. `coverage.csv` summarizes counts before membership and return-data joins. The local audit table and raw holding files contain security identifiers. Keep those local.
* The original run produced 31,427 rows for 754 ticker labels across 50 consecutive quarters. SHA-256 of `flow.csv` was `46a0fbeac10af9a2b7b3fd9ecd925a29200b8f41ad5c58584bf8eb02c6805664`.

## Definition and time alignment

For each calendar quarter end, retain original Form 13F-HR submissions whose filing date falls strictly after the quarter end and no later than 60 calendar days after it. Exclude amended filings and manager CIKs with more than one qualifying original for a quarter. Use only positive SH positions with no put/call designation, deduplicated by accession and nine-character CUSIP. A manager must report at least one such position in both adjacent quarters. The total number of common managers is `cohort`.

Require an unambiguous ticker mapping from the dated lookup in both quarters, an unchanged identifier, at least 20 matched holders in the earlier quarter, and at least one in the later quarter. This last condition prevents treating a vanished security as 100% outflow. `initiators` counts managers first reporting a position in this comparison and `exits` counts those no longer reporting one. Both are measured within the same paired cohort.

```
breadth = (initiators - exits) / prior_holders
        = (holders - prior_holders) / prior_holders
```

Use `available_on` inclusive, 61 calendar days after `period_end`. Apply the new observation only at a trading time on or after that date. Expire each quarter at the following global quarterly cutoff, including when the next observation is missing for that ticker. Never assign zero for missing data. Restrict the join to stocks active at the decision time. To reduce ticker-reuse errors require `period_end` to fall in the same membership interval as the decision. The 2026 Q2 observation first becomes usable on 2026-08-30.

## Limits

Disclosures are delayed and apply to a restricted set of reporting managers and securities. Confidential treatment, small positions omitted under reporting rules, reorganizations, overlapping adviser reporting and changes in mandate or filing structure can mimic entries or exits. Counts do not distinguish a one-share holding from a large holding. Stable identifiers make the proxy less sensitive to ordinary splits, but exclude some reorganizations and delistings. State Street's coverage also limits the mapping universe. Securities must pass contemporaneous identifier checks, yet public ticker labels can reflect later renaming. SEC bulk files are retrospective extracts of public submissions. The dates implement a conservative filing lag, not a historical record of every vendor correction. Results require separate checks of symbol histories, data availability and returns.

## Secondary identifier check

Run `python3 mapping_check.py` after the first pass with the supplied `vanguard.json` and `SEC_USER_AGENT` set. The script uses issuer labels attached to 49 timely original [Vanguard filings](https://13f.info/manager/0000102909-vanguard-group-inc) from 2013 Q4 to 2025 Q4 as a second check on the State Street lookup. The filing sets differ but both use the same symbol-label provider. Missing secondary coverage is retained. If the second filing contains any different security identifier for the same ticker and quarter, the observation is treated as unavailable.

The check found 29,862 ticker-quarter labels with an exact match and four conflicts. Both an exact match and a conflict can occur for one label if there are multiple securities. `mapping_ambiguity.csv` lists the four rejected observations. `flow_checked.csv` contains 31,423 observations after dropping them. Its SHA-256 is `47391d33e3ac5245ee5b56fc449ad5b1c146b0e26bb7ad87d7f87eb28ac37cae`. Use the checked file for research. Never substitute a stale quarterly signal for a missing or rejected observation.
