"""Require historical 13F ticker / issuer, SEC historical issuer name and filing accession."""
from check import *
from datetime import date
from quarters import build, delta, panel
import html

def normalize(s):
    s=html.unescape(s).upper().replace('BLOCK H & R','H R BLOCK').replace('HALF ROBERT','ROBERT HALF')
    s=re.sub(r'/[A-Z]{2}/?$', '',s)
    tokens=re.sub('[^A-Z0-9 ]',' ',s.replace("'",'').replace('`','')).split()
    expand={'GRP':'GROUP','INVT':'INVESTMENT','INVST':'INVESTMENT','MGMT':'MANAGEMENT','LABS':'LABORATORIES','AIRLS':'AIRLINES','CHEM':'CHEMICAL','FINL':'FINANCIAL','FINANL':'FINANCIAL','SYS':'SYSTEMS','RUBR':'RUBBER','HLDGS':'HOLDINGS','INDS':'INDUSTRIES','INTL':'INTERNATIONAL','INTERNATL':'INTERNATIONAL','NATL':'NATIONAL','RLTY':'REALTY','TR':'TRUST','UN':'UNION','CBELL':'CAMPBELL'}
    skip={'INC','CORP','CORPORATION','IN','INCORPORATED','CO','COMPANY','PLC','LIMITED','LTD','THE','DEL','DE','NE','IND','NEW'}
    norm=''.join(expand.get(x,x) for x in tokens if x not in skip)
    if norm in ('ZIONSBANCORPORATIONNA','ZIONSBANCORPORATIONNATIONALASSOCIATION'):
        return 'ZIONSBANCORPORATION'
    return norm

def export(name,rows):
    with open(name,'w') as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)

def align():
    pub=json.loads(Path('publication.json').read_text())['dates']
    ref={(int(r['year']),int(r['quarter'])):r['acc']for r in csv.DictReader(open('crosswalk.csv'))}
    issuer=defaultdict(list)
    for x in csv.DictReader(open('issuer_dates.csv')):
        dt=date.fromisoformat(x['period_end'])
        acc=ref.get((dt.year,(dt.month+2)//3))
        if acc not in pub:continue
        issuer[x['ticker']].append(dict(x,acc=acc,pub=pub[acc]))
    mapping=[]
    evidence=[]
    for r in rows:
        t=r['t'];c=int(r['newcik'])
        if t in {'NAVI','PARA'}:continue
        raw=json.loads(Path(f'cache/{c}.json').read_text())
        filings={(x['filed'],x['accn'])for tag in raw['facts'].values()for x in tag}
        candidates=[]
        for sec in by_id[c]:
            if not r['st']<=sec['filed']<r['en'] or (sec['filed'],sec['accn']) not in filings:continue
            for held in issuer[t]:
                if not r['st']<=held['period_end']<held['pub']<r['en']:continue
                if abs(delta(sec['filed'],held['period_end']))>100:continue
                if normalize(held['issuer'])!=normalize(sec['issuer']):continue
                v=dict(ticker=t,cik=c,member_from=r['st'],member_until=r['en'],confirmed=max(sec['filed'],held['pub']),
                       issuer_13f=held['issuer'],period_13f=held['period_end'],filed_13f=held['pub'],accession_13f=held['acc'],
                       issuer_sec=sec['issuer'],filed_sec=sec['filed'],accession_sec=sec['accn'])
                candidates.append(v)
        if not candidates:
            print('missing',t);continue
        candidates.sort(key=lambda x:(x['confirmed'],x['filed_sec'],x['period_13f']))
        mapping.append(candidates[0]); evidence.extend(candidates)
    export('mapping.csv',mapping);export('evidence.csv',evidence)
    by_t={q['ticker']:q['cik']for q in mapping}
    Path('cik_map.json').write_text(json.dumps(dict(explicit=by_t),indent=2))
    print(len(mapping),len(set(by_t.values())),len(evidence))
    return mapping

def make():
    mapping=align()
    recs=build({q['ticker']:q['cik']for q in mapping},'all.csv')
    by_t={q['ticker']:q for q in mapping}
    eligible=[q for q in recs if by_t[q['ticker']]['confirmed']<=q['filed']<by_t[q['ticker']]['member_until']]
    export('quarters.csv',eligible)
    selected={r['ticker']for r in eligible if r['accel'] is not None}
    info=dict(tickers_confirmed=len(mapping),issuers_confirmed=len({q['cik']for q in mapping}),eligible_rows=len(eligible),usable_rows=sum(r['accel'] is not None for r in eligible),usable_tickers=len(selected),
    usable_issuers=len({r['cik']for r in eligible if r['accel'] is not None}),
    sha256=hashlib.sha256(Path('quarters.csv').read_bytes()).hexdigest())
    print(info)
    Path('quarters.csv.metadata.json').write_text(json.dumps(info,indent=2))

if __name__=='__main__':make()
