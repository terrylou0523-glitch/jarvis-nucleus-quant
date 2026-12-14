"""Secondary historical ticker-ID check. Never attach returns to this step."""
import csv, hashlib, json, os, time, urllib.request
from pathlib import Path
from panel import quarter, rows, write, parse, D

def validate():
    refs={r['acc']:r for r in json.loads(Path('vanguard.json').read_text())}
    if len(refs)!=49: raise ValueError('Incomplete Vanguard check')
    accepted=set()
    for f in Path('.').glob('*_form13f.tsv'):
        for row in rows(f,'\t'):
            acc=row['ACCESSION_NUMBER'].replace('-','')
            if acc not in refs or row['SUBMISSIONTYPE']!='13F-HR':continue
            ref=refs[acc]
            q=quarter(int(ref['year']),int(ref['quarter']))
            if int(row['CIK'])==102909 and parse(row['PERIODOFREPORT'])==q and q<parse(row['FILING_DATE'])<=q+60*D:
                accepted.add(acc)
    primary={(r['ticker'],r['period_end']):r['cusip'] for r in rows('audit.csv')}
    conflict=set()
    matched=set()
    for acc in sorted(accepted):
        ref=refs[acc]
        q=str(quarter(int(ref['year']),int(ref['quarter'])))
        url='https://13f.info/data/13f/'+acc
        if not (acc.isdigit() and len(acc)==18 and url==ref['url']):raise ValueError('Unexpected source')
        path=Path('crosswalk',acc+'.json')
        if path.exists():
            raw=path.read_bytes()
        else:
            time.sleep(1)
            req=urllib.request.Request(url,headers={'User-Agent':os.environ['SEC_USER_AGENT']})
            with urllib.request.urlopen(req, timeout=45) as response:
                raw=response.read()
        if hashlib.sha256(raw).hexdigest()!=ref['sha256']:raise ValueError('Changed source '+url)
        if not path.exists():path.write_bytes(raw)
        for ticker,issuer,cl,cusip,*other in json.loads(raw)['data']:
            key=((ticker or '').replace('.','-').upper(),q)
            if key not in primary:continue
            if primary[key]!=cusip:
                conflict.add(key)
            else:
                matched.add(key)
    print('Accepted crosswalks:',len(accepted),'Matching rows:',len(matched),'Conflicts:',len(conflict))
    write('mapping_ambiguity.csv','ticker period_end',sorted(conflict))
    with open('flow.csv') as src,open('flow_checked.csv','w') as dst:
        reader=csv.DictReader(src)
        writer=csv.DictWriter(dst,fieldnames=reader.fieldnames,lineterminator='\n')
        writer.writeheader()
        for row in reader:
            if (row['ticker'],row['period_end']) not in conflict:writer.writerow(row)
if __name__=='__main__':
    validate()
