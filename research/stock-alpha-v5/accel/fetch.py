"""PIT quarterly USD series from SEC Company Facts. Request pace < 3 requests/sec."""
from pathlib import Path
from datetime import date,datetime,timezone
import hashlib, csv, json, time, gzip, threading, urllib.request,urllib.error,concurrent.futures as cf,sys
import os
UA=os.environ.get("SEC_USER_AGENT","")
AGENCY='https://data.sec.gov/api/xbrl/companyfacts/CIK{:010d}.json'
TICKERS='https://www.sec.gov/files/company_tickers.json'
pace=threading.Lock()
last=0.
def read(url):
 if not UA: raise ValueError("Set SEC_USER_AGENT to an appropriate name and contact.")
 global last
 with pace:
  time.sleep(max(0,last+.35-time.monotonic()))
  last=time.monotonic()
 req=urllib.request.Request(url,headers={"User-Agent":UA,"Accept":"application/json","Accept-Encoding":"gzip"})
 with urllib.request.urlopen(req,timeout=30) as resp:
  body=resp.read(25000000)
  data=gzip.decompress(body) if body[:2]==b'\x1f\x8b' else body
  return json.loads(data), dict(url=url,sha256=hashlib.sha256(data).hexdigest(),retrieved=datetime.now(timezone.utc).isoformat(),last_modified=resp.headers.get("Last-Modified"))
def save(cik):
 p=Path(f"cache/{cik}.json")
 if p.exists():return
 try:
  info,meta=read(AGENCY.format(cik))
  assert int(info['cik'])==cik
  facts=info['facts'].get('us-gaap',{})
  acc=dict(meta=meta,cik=cik,name=info['entityName'],facts={})
  for tag,unit in [('EarningsPerShareDiluted','USD/shares'),('NetIncomeLoss','USD')]:
   items=facts.get(tag,{}).get("units",{}).get(unit,[])
   acc['facts'][tag]=[r for r in items if 'start' in r and r['form'] in ('10-K','10-Q','10-Q/A','10-K/A') and r['end']>='2011-01-01' and r['filed']<='2026-12-11']
  p.write_text(json.dumps(acc,separators=(',',':')))
  print('ok',cik,acc['name'],*[len(s)for s in acc['facts'].values()],flush=True)
 except Exception as exc:
  print('err',cik,str(exc)[:140],flush=True)
  if getattr(exc,'code',None)==429:raise

if __name__ == '__main__':
 src=Path(sys.argv[1] if len(sys.argv)>1 else "universe.csv")
 Path('cache').mkdir(exist_ok=True)
 if not Path('mapping.json').exists():
  data,meta=read(TICKERS)
  Path('mapping.json').write_text(json.dumps(dict(meta=meta,mapping={d['ticker']:d['cik_str'] for d in data.values()})))
 secmap=json.loads(Path('mapping.json').read_text())['mapping']
 u=[r for r in csv.DictReader(src.open())]
 explicit={r['ticker']:int(float(r['CIK'])) for r in u if r['CIK']}
 remaining={r['ticker']:secmap[r['ticker']] for r in u if r['ticker'] not in explicit and r['ticker'] in secmap}
 Path('cik_map.json').write_text(json.dumps(dict(explicit=explicit,secmap=remaining),indent=2))
 print('CIKs',len(explicit),len(remaining),flush=True)
 ciks=list(dict.fromkeys(explicit.values()))
 with cf.ThreadPoolExecutor(max_workers=6) as ex:
  # bounded in-flight jobs, cease on throttling
  it=iter(ciks)
  jobs={ex.submit(save,c) for c in [next(it) for _ in range(min(6,len(ciks)))]}
  while jobs:
   done,jobs=cf.wait(jobs,return_when=cf.FIRST_COMPLETED)
   for job in done:
    job.result()
    c=next(it,None)
    if c is not None:jobs.add(ex.submit(save,c))
