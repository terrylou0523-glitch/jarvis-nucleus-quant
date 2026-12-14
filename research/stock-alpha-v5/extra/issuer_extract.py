from pathlib import Path
import csv, json, hashlib, calendar, sys
from datetime import date
base=Path(sys.argv[1]) if len(sys.argv)>1 else Path('flow')
candidates={x['t'] for x in csv.DictReader(open('candidates.csv')) if not x['cik'] and x['newcik'] and x['issuer']}
issuers=[]
refs=[]
audit={(r['ticker'],r['period_end'],r['cusip']) for r in csv.DictReader((base/'audit.csv').open())}
for ref in csv.DictReader((base/'crosswalk.csv').open()):
    if not ref['manager'].startswith('0000093751-'):continue
    payload=(base/'crosswalk'/(ref['acc']+'.json')).read_bytes()
    assert hashlib.sha256(payload).hexdigest()==ref['sha256']
    refs.append(ref)
    y,m=int(ref['year']),int(ref['quarter'])*3
    dt=date(y,m,calendar.monthrange(y,m)[1]).isoformat()
    for row in json.loads(payload)['data']:
        t,name,cl,cusip=row[:4]
        if t in candidates and (t,dt,cusip) in audit:
            issuers.append(dict(ticker=t,period_end=dt,issuer=name))
for name,out in [('issuer_dates.csv',issuers),('crosswalk.csv',refs)]:
    with open(name,'w') as f:
        w=csv.DictWriter(f,fieldnames=list(out[0]));w.writeheader();w.writerows(out)
