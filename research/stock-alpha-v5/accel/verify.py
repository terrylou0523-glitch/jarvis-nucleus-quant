"""Rebuild truncated SEC histories to test for changes in formerly visible data."""
from quarters import panel, delta
from pathlib import Path
import csv, json, hashlib, gzip
from collections import defaultdict, Counter


def verify(path='quarters.csv'):
    primary=json.loads(Path('cik_map.json').read_text())['explicit']
    metadata=json.loads(Path(path+'.metadata.json').read_text())
    assert not metadata['missing'],metadata['missing']
    assert metadata['sha256']==hashlib.sha256(Path(path).read_bytes()).hexdigest()
    by_ticker=defaultdict(list)
    for q in csv.DictReader(Path(path).open()):
        by_ticker[q['ticker']].append(q)
    checks=Counter()
    cutoffs=['2017-12-31','2020-12-31','2023-12-31','2026-08-18']
    end_dates=[]
    audit=Counter()
    for ticker,cik in sorted(primary.items()):
        raw=json.loads(Path(f'cache/{cik}.json').read_text())
        assert raw['cik']==cik
        full=panel(raw,ticker)
        rows=[q for q in full if q['end']>='2012-01-01']
        assert len(rows)==len(by_ticker[ticker]),ticker
        assert len(rows)==len({r['end'] for r in rows})==len({r['accn'] for r in rows}),ticker
        for r,ref in zip(rows,by_ticker[ticker]):
            assert all((str(v) if v is not None else '')==ref[k] for k,v in r.items()),ticker
            assert 0<delta(r['filed'],r['end'])<=150
            if r['ni'] is not None:
                assert 75<=1+delta(r['end'],r['start'])<=105
            if r['method']=='FY_MINUS_9M':
                assert r['nine_filed'] < r['filed'] and r['nine_accn'] != r['accn'] and r['fp']=='Q4'
            if r['accel'] is not None:
                assert r['prior_filed']<r['filed'] and r['prev_filed']<r['filed']
                assert 350<=delta(r['end'],r['prior_end'])<=380 and 75<=delta(r['end'],r['prev_end'])<=105
                assert r['ni']>0 and r['prior_ni']>0
                assert abs(r['ni']/r['prior_ni']-1-r['prev_yoy']-r['accel'])<1e-9
            end_dates.append(r['filed'])
        for cutoff in cutoffs:
            trimmed={**raw,'facts':{tag:[x for x in facts if x['filed']<=cutoff] for tag,facts in raw['facts'].items()}}
            truncated=panel(trimmed,ticker)
            ref=[x for x in full if x['filed']<=cutoff]
            assert truncated==ref,(ticker,cutoff)
            checks[cutoff]+=len(ref)
        sample=[r for r in rows if '2014-01-01'<=r['filed']<='2026-08-18']
        audit['rows']+=len(sample)
        audit['ni']+=sum(r['ni'] is not None for r in sample)
        audit['accel']+=sum(r['accel'] is not None for r in sample)
        audit['tickers_with_ni']+=int(any(r['ni'] is not None for r in sample))
        audit['tickers_with_accel']+=int(any(r['accel'] is not None for r in sample))
    report=dict(rebuilt_including_warmup=checks,earliest_filed=min(end_dates),latest_filed=max(end_dates),
                tickers=len(primary),ciks=len(set(primary.values())),sample_by_filed_2014_to_2026_08_18=audit,
                panel_sha256=metadata['sha256'])
    Path('verification.json').write_text(json.dumps(report,indent=2))
    print(report)
    with gzip.GzipFile('raw.jsonl.gz',mode='wb',mtime=0) as blob:
        for cik in sorted(set(primary.values())):
            blob.write(Path(f'cache/{cik}.json').read_bytes()+b'\n')

if __name__=='__main__':
    verify()
