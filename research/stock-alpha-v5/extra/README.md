# Supplemental former members with dated issuer evidence

Use only `quarters.csv` as an addition to the main file for a separate sensitivity check. Select rows strictly after the filing date and before the membership end in `mapping.csv`. Join the latest report before excluding null acceleration. The generated intermediate `all.csv` contains unrestricted issuer histories for validating calculations and must stay out of the trading sample. UA and UAA are two classes of one issuer.

## Scope

The supplied candidate audit identified 92 intervals without a primary CIK and with a possible current CIK. Six intervals lacked historical issuer evidence. PARA failed issuer concordance. NAVI had a different historical CIK. These eight were excluded. Of 84 confirmed intervals, 70 have at least one eligible acceleration signal. Historical securities without usable prices or current CIK candidates remain absent, so survivorship and coverage bias remain. The audit uses no returns. Ticker labels attached to historical filings by 13f.info can be retrospective. This exercise verifies identities in a partially observed sample and cannot establish original, as-traded ticker history.

## Evidence

* Each accepted ticker had a dated State Street 13F issuer name during its membership. The security label came from 13f.info with a matching security identifier in the underlying flow audit. The SEC submissions history confirms the accession number, report date, form and filing date. See `crosswalk.csv`, `issuer_dates.csv` and `publication.json`.
* The same issuer name, normalized for abbreviations, punctuation and legal suffixes, had to appear on an EDGAR 10-Q or 10-K master-index entry during membership within 100 days of the 13F reporting date. The issuer CIK, accession and filing date must also appear in SEC Company Facts. The quarterly index extracts include reference URLs and hashes. No financial returns or performance targets enter the matching rules.
* The first confirmation is the later of the two filing dates on the earliest matching pair. Earlier reports may provide accounting history but cannot enter the supplemental sample as signals. Ending membership dates are excluded. See `mapping.csv` for first matches and `evidence.csv` for all qualifying pairs.
* The same original-filing GAAP net income method as the main file applies. Quarterly amounts are direct or for Q4 annual less earlier nine months. Both current and prior-year profits must be positive for growth. Acceleration is the difference between consecutive quarterly YoY rates. No EPS adjustments or price information enter the measure.

## Reproduce

Run in the extracted directory using Python 3.10 or newer.

```sh
python restore.py
python link.py
python audit.py
```

The last step checks the accounting histories, issuer alignment and four truncated samples. `supplement_check.json` records the resulting visible counts and input hashes. `verification.json` covers pre-filter accounting histories only.

A fresh SEC retrieval uses `harvest.py` and `pubdates.py` with SEC_USER_AGENT set to a valid identity and contact. Use a new directory when refreshing, since the SEC download code reuses cached files. To prepare the issuer extract independently, pass the flow archive directory with its exact crosswalk JSON files and audit.csv to `issuer_extract.py`. The included issuer extract suffices for offline replication.
