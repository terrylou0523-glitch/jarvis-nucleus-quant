from pathlib import Path
from fetch import *
import zipfile, io, re
rows=[r for r in csv.DictReader(open('candidates.csv')) if not r['cik'] and r['newcik'] and r['issuer']]
ciks=set(int(r['newcik'])for r in rows)
def idx(year,quarter):
 global last
 url=f'https://www.sec.gov/Archives/edgar/full-index/{year}/QTR{quarter}/master.zip'
 target=Path(f'index/{year}Q{quarter}.json')
 if target.exists():return
 import fetch
 with fetch.pace:
  time.sleep(max(0,fetch.last+.35-time.monotonic()));fetch.last=time.monotonic()
 req=urllib.request.Request(url,headers={'User-Agent':UA})
 try:
  with urllib.request.urlopen(req,timeout=25) as f:data=f.read()
  with zipfile.ZipFile(io.BytesIO(data)) as z:txt=z.read('master.idx').decode('latin1').splitlines()
  subset=[]
  for line in txt:
   items=line.split('|')
   if len(items)!=5 or not items[0].isdigit() or items[2] not in {'10-Q','10-K'}:continue
   cik,name,form,filed,link=items
   if int(cik) in ciks or 'NAVIENT' in name.upper():
    subset.append(dict(cik=int(cik),issuer=name,form=form,filed=filed,accn=link.split('/')[-1].removesuffix('.txt')))
  target.write_text(json.dumps(dict(url=url,sha256=hashlib.sha256(data).hexdigest(),retrieved=datetime.now(timezone.utc).isoformat(),rows=subset)))
  print('index',year,quarter,len(subset),flush=True)
 except Exception as e:
  print('err',url,e,flush=True)
  if getattr(e,'code',None)==429:raise
if __name__=='__main__':
 if not UA:raise ValueError('Set SEC_USER_AGENT before using the SEC website.')
 Path('index').mkdir(exist_ok=True)
 Path('cache').mkdir(exist_ok=True)
 with cf.ThreadPoolExecutor(max_workers=4) as ex:
  for y in range(2015,2027):
   list(ex.map(lambda q:idx(y,q),range(1,5 if y<2026 else 3)))
  for c in sorted(ciks-{1826011,2152623}):save(c)
