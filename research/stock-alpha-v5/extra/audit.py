from link import *
from verify import verify
from collections import Counter
def audit():
    verify('all.csv')
    confirmed={r['ticker']:r for r in csv.DictReader(open('mapping.csv'))}
    evidence=list(csv.DictReader(open('evidence.csv')))
    publication=json.loads(Path('publication.json').read_text())
    pub=publication['dates']
    for x in evidence:
        assert x['confirmed']==max(x['filed_sec'],x['filed_13f'])<x['member_until']
        assert x['member_from']<=x['period_13f']<x['filed_13f']==pub[x['accession_13f']]
        assert x['member_from']<=x['filed_sec']
        assert x['period_13f']==publication['report_periods'][x['accession_13f']]
        assert abs(delta(x['filed_sec'],x['period_13f']))<=100
        assert normalize(x['issuer_sec'])==normalize(x['issuer_13f'])!=''
        assert any(x['filed_sec']==r['filed'] and x['issuer_sec']==r['issuer'] and x['accession_sec']==r['accn'] for r in by_id[int(x['cik'])])
    output=list(csv.DictReader(open('quarters.csv')))
    assert len({(r['ticker'],r['end'])for r in output})==len(output)
    for q in output:
        e=confirmed[q['ticker']]
        assert e['cik']==q['cik'] and e['confirmed']<=q['filed']<e['member_until']
    counts={}
    for cutoff in ['2017-12-31','2020-12-31','2023-12-31','2026-08-18']:
        evidence_as_of={}
        for row in evidence:
            if row['filed_sec']<=cutoff and row['filed_13f']<=cutoff:
                evidence_as_of.setdefault(row['ticker'],row)
        for t,e in evidence_as_of.items():
            assert confirmed[t]==e
        b=[q for q in csv.DictReader(open('all.csv')) if q['filed']<=cutoff and q['ticker'] in evidence_as_of and evidence_as_of[q['ticker']]['confirmed']<=q['filed']<evidence_as_of[q['ticker']]['member_until']]
        assert b==[q for q in output if q['filed']<=cutoff]
        counts[cutoff]=len(b)
    report=dict(mapping=len(confirmed),evidence_rows=len(evidence),visible_rows_at_cutoff=counts,source_files={str(p):hashlib.sha256(p.read_bytes()).hexdigest()for p in sorted(list(Path('.').glob('*.csv'))+list(Path('index').glob('*.json'))+[Path('publication.json'),Path('raw.jsonl.gz')])})
    print(counts)
    Path('supplement_check.json').write_text(json.dumps(report,indent=2))
if __name__=='__main__':audit()
