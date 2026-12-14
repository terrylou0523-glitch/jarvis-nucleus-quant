"""Cross-check standalone Q4 net income with full-year income less original nine months."""
from collections import Counter
import json
from pathlib import Path
from quarters import panel, unique, NI, delta


def audit():
    counts=Counter()
    primary=json.loads(Path('cik_map.json').read_text())['explicit']
    for cik in sorted(set(primary.values())):
        raw=json.loads(Path(f'cache/{cik}.json').read_text())
        rows=panel(raw,'')
        source=raw['facts'][NI]
        for q in rows:
            if q['fp']!='Q4' or q['method']!='DIRECT' or not '2014-01-01'<=q['filed']<='2026-08-18':
                continue
            counts['direct_q4']+=1
            fy=unique([x for x in source if x['accn']==q['accn'] and x['end']==q['end']],350,380)
            q3=[r for r in rows if r['fp']=='Q3' and r['fy']==q['fy'] and r['filed']<q['filed'] and delta(q['start'],r['end'])==1]
            if not fy or len(q3)!=1:
                continue
            nine=unique([x for x in source if x['accn']==q3[0]['accn'] and x['end']==q3[0]['end'] and x['start']==fy['start']],260,285)
            if not nine:
                continue
            counts['q4_audited']+=1
            err=abs(q['ni']-(fy['val']-nine['val']))
            if err==0:
                counts['match_exact']+=1
            if err<=max(1_000_000,0.01*abs(q['ni'])):
                counts['match_within_one_percent_or_usd_million']+=1
            if err>max(1_000_000,0.10*abs(q['ni'])):
                counts['off_by_over_ten_percent_and_usd_million']+=1
    print(counts)
    Path('q4_audit.json').write_text(json.dumps(counts,indent=2))

if __name__=='__main__':
    audit()
