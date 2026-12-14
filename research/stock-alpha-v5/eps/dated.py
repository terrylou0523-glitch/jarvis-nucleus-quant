"""Match snapshot dates to exactly dated eps_estimate commits. No interpolation.
Input: eps_estimate.csv (panel.py) and cached DoltHub logs. Re-fetch on a cache miss.
"""
import csv
from collections import defaultdict
from datetime import date, datetime
from pathlib import Path
import hashlib
import json
import re
import httpx

BASE = 'https://www.dolthub.com/api/v1alpha1/post-no-preference/earnings'
QUERY = "SELECT commit_hash,date,message FROM dolt_log WHERE message LIKE '%eps_estimate%' LIMIT 500"
MIRROR = "https://huggingface.co/datasets/siddharthmb/stocks-earnings-eps_estimate/commit/ca2ee315ce1cf7f9743cb36b7e849e031a084b0a"
MIRROR_SHA = '95f3f496be079f750de6a03c7b6bf68646f8a40e053cd9564f3883f681016ed5'
CACHE = Path('dolt_full.txt')

if not CACHE.exists():
    r=httpx.get(BASE,params={'q':QUERY},timeout=150,follow_redirects=True)
    r.raise_for_status()
    CACHE.write_bytes(r.content)
data = json.loads(CACHE.read_text())
assert data['query_execution_status']=='Success' and data['sql_query']==QUERY
assert len(data['rows']) < 500
with Path('eps_estimate.csv').open('rb') as f:
    digest=hashlib.file_digest(f,'sha256').hexdigest()
assert digest == MIRROR_SHA
with Path('eps_estimate.csv').open('rb') as f:
    next(f)
    dates = {line[:10].decode() for line in f}
commits=defaultdict(list)
for r in data['rows']:
    m=re.fullmatch(r'eps_estimate (\d{4}-\d{2}-\d{2}) update',r['message'])
    if m and m[1] in dates:
        commits[m[1]].append(r)
out=[]
audit=[]
for day in sorted(dates):
    matches = commits[day]
    row = dict(date=day,available='',time='',commit='',message='',status='NO_EXACT_COMMIT')
    if len(matches)>1:
        row['status']='AMBIGUOUS'
    elif matches:
        r=matches[0]
        dt=datetime.fromisoformat(r['date'])
        row.update(time=r['date'],commit=r['commit_hash'],message=r['message'])
        if dt.date()<date.fromisoformat(day):
            row['status']='INCONSISTENT_DATES'
        elif dt.date()>date(2026,1,29):
            row['status']='AFTER_MIRROR'
        else:
            row.update(available=dt.date().isoformat(),status='MATCHED')
            out.append(dict(date=day,available=row['available']))
    audit.append(row)
for path,rows in [('dated.csv',out), ('dated_audit.csv',audit)]:
    with Path(path).open('w') as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
meta=dict(source_url=BASE,sql=QUERY,source_license='CC BY-SA 4.0',mirror=MIRROR,mirror_sha256=MIRROR_SHA,
          commit_log_sha256=hashlib.sha256(CACHE.read_bytes()).hexdigest(),mirror_dates=len(dates),
          matched_dates=len(out),first=out[0],last=out[-1],
          notes='Matching commit messages only. Exclude same-day use. No guarantee that mirror rows were never edited. No currency or GAAP methodology fields.')
Path('dated.json').write_text(json.dumps(meta,indent=2)+'\n')
print(meta)
