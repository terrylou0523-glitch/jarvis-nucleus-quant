"""PIT quarterly USD series from SEC Company Facts. Request pace < 3 requests/sec."""
from pathlib import Path
from datetime import date,datetime,timezone
import hashlib, csv, json, time, gzip, threading, urllib.request,urllib.error,concurrent.futures as cf,sys
import os
UA=os.environ.get("SEC_USER_AGENT", "")
AGENCY='https://data.sec.gov/api/xbrl/companyfacts/CIK{:010d}.json'
TICKERS='https://www.sec.gov/files/company_tickers.json'
pace=threading.Lock()
last=0.
def read(url):
 global last
 if not UA: raise ValueError("Set SEC_USER_AGENT to your identity and contact before retrieving public data.")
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
