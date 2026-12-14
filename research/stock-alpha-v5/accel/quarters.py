"""Quarterly GAAP NI acceleration as of first filing. No later filings backfill missing quarters."""
from pathlib import Path
from datetime import date, timedelta
from collections import Counter, defaultdict
import csv, gzip, json, hashlib, math, sys

NI = "NetIncomeLoss"
EPS = "EarningsPerShareDiluted"
TAGS = {NI:"USD",EPS:"USD/shares"}


def delta(a,b):
    return (date.fromisoformat(a)-date.fromisoformat(b)).days


def unique(items, low, high):
    hit={(r['start'],r['val']):r for r in items if low<=1+delta(r['end'],r['start'])<=high
         and isinstance(r['val'],(int,float)) and math.isfinite(r['val'])}
    return next(iter(hit.values())) if len(hit)==1 else None


def panel(raw, ticker):
    # Rebuild issuer quarter records in filing order. SEC frame is assigned ex post and not used.
    filings=defaultdict(lambda: defaultdict(list))
    for tag,rows in raw["facts"].items():
        for r in rows:
            form, fp=r['form'],r['fp']
            if not ((form=='10-Q' and fp in ('Q1','Q2','Q3')) or (form=='10-K' and fp=='FY')):
                continue
            if not 0<delta(r['filed'],r['end'])<=150:
                continue
            key=(r['filed'],r['accn'],r['end'],r['fy'],fp if fp!='FY' else 'Q4')
            filings[key][tag].append(r)
    # A 10-K also contains Q3 results, sometimes with an end date differing
    # slightly from the original Q3 filing. Never count these as Q4.
    last_end=defaultdict(str)
    for (filed,accn,end,fy,fp) in filings:
        last_end[accn]=max(last_end[accn],end)
    quarters=[]
    nine={}
    seen=set()
    for (filed,accn,end,fy,fp), facts in sorted(filings.items()):
        if end in seen or end!=last_end[accn]:continue
        inc=unique(facts[NI],75,105)
        eps=unique(facts[EPS],75,105)
        aux=None
        method='DIRECT' if inc else 'MISSING_NI'
        if fp=='Q3':
            nine_row=unique(facts[NI],260,285)
            if nine_row:
                nine[(fy,nine_row['start'])]=nine_row
        elif fp=='Q4' and not inc:
            full=unique(facts[NI],350,380)
            if full:
                ytd=nine.get((fy,full['start']))
                if ytd and ytd['filed']<filed and 75<=delta(end,ytd['end'])<=105:
                    aux=ytd
                    start=(date.fromisoformat(ytd['end'])+timedelta(days=1)).isoformat()
                    inc=dict(start=start,val=full['val']-ytd['val'])
                    method='FY_MINUS_9M'
        start=(inc or eps or {}).get('start')
        if not start and fp=='Q4':
            # Retain a missing-quarter placeholder to invalidate a stale previous signal.
            if not unique(facts[NI],350,380) and not unique(facts[EPS],350,380):
                continue
        elif not start:
            # Missing standalone NI & EPS, but a six- or nine-month result exists.
            if fp not in ('Q2','Q3') or not (unique(facts[NI],165,285) or unique(facts[EPS],165,285)):
                continue
        if inc and eps and inc['start']!=eps['start']:eps=None
        ni=inc['val'] if inc else None
        q=dict(ticker=ticker,cik=raw['cik'],start=start,end=end,fy=fy,fp=fp,filed=filed,accn=accn,ni=ni,
               eps=eps['val'] if eps else None,method=method,nine_accn=(aux or {}).get('accn'),nine_filed=(aux or {}).get('filed'))
        prior_year=[x for x in quarters if x['fp']==fp and 350<=delta(end,x['end'])<=380 and x['filed']<filed]
        comp=prior_year[0] if len(prior_year)==1 else {}
        base=comp.get("ni")
        yoy=ni/base-1 if ni and ni>0 and base and base>0 else None
        prev_fp={"Q1":"Q4","Q2":"Q1","Q3":"Q2","Q4":"Q3"}[fp]
        prev_q=[x for x in quarters if x['fp']==prev_fp and 75<=delta(end,x['end'])<=105 and x['filed']<filed]
        last=prev_q[0] if len(prev_q)==1 else {}
        prev_yoy=last.get('yoy')
        accel=yoy-prev_yoy if yoy is not None and prev_yoy is not None else None
        q.update(prior_ni=base,yoy=yoy,prev_yoy=prev_yoy,accel=accel,prior_end=comp.get('end'),prev_end=last.get('end'),
                 prior_accn=comp.get('accn'),prev_accn=last.get('accn'),prior_filed=comp.get('filed'),prev_filed=last.get('filed'))
        seen.add(end)
        quarters.append(q)
    return quarters


def build(primary, path='quarters.csv'):
    records=[]
    meta={}
    for ticker,cik in sorted(primary.items()):
        p=Path(f"cache/{cik}.json")
        if not p.exists():continue
        raw=json.loads(p.read_text())
        assert raw['cik']==cik
        meta[ticker]=dict(cik=cik,name=raw["name"],**raw['meta'])
        records.extend(q for q in panel(raw,ticker) if q["end"]>='2012-01-01')
    if not records:return
    with open(path,'w') as out:
        w=csv.DictWriter(out,fieldnames=records[0])
        w.writeheader();w.writerows(records)
    provenance=dict(companyfacts_metadata=meta,source_map=sorted(primary),missing=sorted(set(primary)-meta.keys()),
                    sha256=hashlib.sha256(Path(path).read_bytes()).hexdigest(),tags=TAGS)
    Path(path+'.metadata.json').write_text(json.dumps(provenance,indent=1,ensure_ascii=False))
    print(path,len(meta),len(records),sum(r['accel'] is not None for r in records),Counter(r['method'] for r in records))
    return records

if __name__=='__main__':
    m=json.loads(Path('cik_map.json').read_text())
    build(m['explicit'],sys.argv[1] if len(sys.argv)>1 else 'quarters.csv')
