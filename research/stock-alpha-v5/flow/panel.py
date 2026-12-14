"""Rebuild lagged institutional breadth from original EDGAR 13F filings; no prices."""
import csv,json,gzip,hashlib,datetime,sys,collections,calendar,functools,os
from pathlib import Path
from collections import defaultdict, Counter
from datetime import date,timedelta
D=timedelta(days=1)
@functools.lru_cache(None)
def parse(s):
    return datetime.datetime.strptime(s,'%d-%b-%Y').date()
def rows(path,sep=','):
    with open(path,encoding='utf-8-sig') as f:
        yield from csv.DictReader(f,delimiter=sep,quoting=csv.QUOTE_MINIMAL if sep==',' else csv.QUOTE_NONE)
def quarter(y,q):
    m=3*q
    return date(y,m,calendar.monthrange(y,m)[1])
def write(name,headers,values):
    with open(name+'.tmp','w') as f:
        w=csv.writer(f,lineterminator='\n')
        w.writerow(headers.split())
        w.writerows(values)
    os.replace(name+'.tmp',name)
def build(universe):
    us={r['ticker'] for r in rows(universe)}
    # Isolate original, on-time quarterly filings. One independent filing per CIK.
    byacc={}; filings=defaultdict(lambda:defaultdict(set))
    bulk=sorted(Path('.').glob('*_form13f.json'))
    assert len(bulk)==54, 'missing SEC archives'
    for src in bulk:
        for row in rows(src.with_suffix('.tsv'),'\t'):
            if row['SUBMISSIONTYPE']!='13F-HR':continue
            try:q,day=parse(row['PERIODOFREPORT']),parse(row['FILING_DATE'])
            except ValueError:continue
            if not (q<day<=q+60*D and q>=date(2013,12,31) and q.month%3==0 and q.day==calendar.monthrange(q.year,q.month)[1]):continue
            acc=row['ACCESSION_NUMBER'].replace('-','')
            cik=int(row['CIK'])
            filings[q][cik].add(acc)
            byacc[acc]=(q,day,cik)
    unique={a for q in filings.values() for recs in q.values() if len(recs)==1 for a in recs}
    valid={a:byacc[a] for a in sorted(unique)}
    # 13f.info used exclusively for ticker labels attached to CUSIPs in contemporaneous SEC filings.
    links=defaultdict(lambda:defaultdict(set))
    issuers=defaultdict(set)
    accepted=[]
    for ref in rows('crosswalk.csv'):
        if ref['manager'] != '0000093751-state-street-corp':continue
        a=ref['acc']
        if a not in valid:continue
        q,day,cik=valid[a]
        assert int(ref['manager'][:10])==cik
        assert q==quarter(int(ref['year']),int(ref['quarter']))
        b=Path('crosswalk',a+'.json').read_bytes()
        assert hashlib.sha256(b).hexdigest()==ref['sha256']
        accepted.append(a)
        for entry in json.loads(b)['data']:
            ticker,issuer,cl,cusip=entry[:4]
            if not ticker or not cusip or len(cusip)!=9:continue
            t=ticker.replace('.','-').upper()
            if t not in us:continue
            links[q][t].add(cusip)
            issuers[q,t,cusip].add(issuer)
    print(len(bulk),'bulk quarters',len(accepted),'crosswalk filings',len(links),'crosswalk quarters',flush=True)
    link={}
    for q,d in links.items():
        ids=Counter(id for ids in d.values() for id in ids)
        link[q]={t:next(iter(ids_)).encode() for t,ids_ in d.items() if len(ids_)==1 and ids[next(iter(ids_))]==1}
    qlist=sorted(filings)
    # Every manager must have at least one qualifying SH long position. Holdings are binary.
    expected={q:set(d.values()) for q,d in link.items()}
    byq=defaultdict(dict)
    for src in bulk:
        with gzip.open(src.with_suffix('.gz'),'rb') as f:
            for line in f:
                a,_,tail=line.partition(b' ')
                acc=a.decode().replace('-','')
                if acc not in valid:continue
                q,day,cik=valid[acc]
                keep=expected.get(q)
                if keep is None:continue
                byq[q][cik]=keep.intersection(tail.split())
        print(src.stem,'processed',flush=True)
    out=[];stats=[];audit=[]
    for p,q in zip(qlist,qlist[1:]):
        if not 89<=(q-p).days<=92:continue
        L,R=byq[p],byq[q]
        ciks=L.keys() & R.keys()
        if len(ciks)<1000:continue
        left=Counter();right=Counter();buys=Counter();sales=Counter()
        for cik in ciks:
            a=L[cik];b=R[cik]
            left.update(a);right.update(b)
            buys.update(b-a);sales.update(a-b)
        before=len(out)
        for t,c in sorted(link[q].items()):
            if link[p].get(t)!=c or left[c]<20 or right[c]==0:continue
            assert right[c]-left[c]==buys[c]-sales[c]
            signal=(buys[c]-sales[c])/left[c]
            out.append([t,q,q+61*D,len(ciks),left[c],right[c],buys[c],sales[c],signal])
            audit.append([t,q,c.decode(),'|'.join(sorted(issuers[q,t,c.decode()]))])
        stats.append([q,q+61*D,len(filings[q]),len(byq[q]),len(ciks),len(link[q]),len(out)-before])
    assert len(stats)==50 and len(links)==51 and len(accepted)==51, 'incomplete quarter coverage or ambiguous mapping files'
    assert len(out)==len(set((r[0],r[1]) for r in out))
    print('final',len(out),'signals',len({r[0] for r in out}),'tickers',len(stats),'quarters')
    write('coverage.csv','period_end available_on original_ciks eligible_ciks cohort mapped signals',stats)
    write('audit.csv','ticker period_end cusip issuer',audit)
    write('flow.csv','ticker period_end available_on cohort prior_holders holders initiators exits breadth',out)
    Path('sources.json').write_text(json.dumps(dict(source='https://www.sec.gov/data-research/sec-markets-data/form-13f-data-sets',files=[json.loads(f.read_text()) for f in bulk],crosswalk=[r for r in rows('crosswalk.csv') if r['acc'] in accepted],universe_sha256=hashlib.sha256(Path(universe).read_bytes()).hexdigest()),indent=2))
if __name__=='__main__':
    build(sys.argv[1])
