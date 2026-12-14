from fetch import *
import calendar
refs={}
for x in csv.DictReader(open('crosswalk.csv')):
 y,m=int(x['year']),int(x['quarter'])*3
 refs[x['acc']]=date(y,m,calendar.monthrange(y,m)[1]).isoformat()
def map_dates():
 raw,meta=read("https://data.sec.gov/submissions/CIK0000093751.json")
 filings=raw['filings']
 datasets=[filings['recent']]
 metas=[meta]
 print([(r['name'],r['filingFrom'],r['filingTo']) for r in filings['files']][:8])
 for f in filings['files']:
  if f['filingTo']>='2014-01-01':
   d,meta=read('https://data.sec.gov/submissions/'+f['name'])
   datasets.append(d);metas.append(meta)
 out={}
 for d in datasets:
  for accn,dt,form,period in zip(d['accessionNumber'],d['filingDate'],d['form'],d['reportDate']):
   accn=accn.replace('-','')
   if accn in refs and form.startswith('13F-HR'):
    if refs[accn]!=period: print('Invalid period',accn,period,refs[accn]);continue
    out[accn]=dt
 print(len(out),len(refs),sorted(set(refs)-set(out)))
 Path('publication.json').write_text(json.dumps(dict(source=metas,dates=out,report_periods={k:refs[k]for k in out}),indent=2))
if __name__=='__main__':
 map_dates()
