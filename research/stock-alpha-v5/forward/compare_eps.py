"""Protocol v5 EPS data audit. Run python compare_eps.py --help for usage."""
import argparse
from collections import Counter
from datetime import date, datetime, timedelta
from hashlib import sha256
from pathlib import Path
import csv
import json
import math


def load_frozen(path):
    meta = json.loads(path.with_suffix('.json').read_text())
    if sha256(path.read_bytes()).hexdigest() != meta['snapshot_sha256']:
        raise ValueError(f'Checksum failed for {path}')
    with path.open() as f:
        rows = list(csv.DictReader(f))
    keys = {(r['ticker'],r['period']) for r in rows}
    expected = {(x,p) for x,_ in keys for p in ('0q','+1q')}
    if keys != expected or len(keys) != len(rows) or len(keys) != 2*meta['universe_count']:
        raise ValueError(f'Incomplete or duplicate universe for {path}')
    if not all(meta['started'] <= r['observed_at_utc'] <= meta['ended'] for r in rows):
        raise ValueError(f'Time mismatch for {path}')
    return rows


def check(r):
    if r['status'] != 'OK':
        return r['status']
    seen = datetime.fromisoformat(r['observed_at_utc']).date()
    until_end = (date.fromisoformat(r['period_end']) - seen).days
    if not (0 <= until_end <= (100 if r['period']=='0q' else 200)):
        return 'PERIOD_OUT_OF_WINDOW'
    if not float(r['analysts']) >= 5:
        return 'LOW_COVERAGE'
    if not math.isfinite(float(r['eps'])) or float(r['eps']) <= 0:
        return 'NONPOSITIVE_OR_INVALID_EPS'
    return 'CHECKED'


def stamp(text):
    value = datetime.fromisoformat(text)
    if value.utcoffset() != timedelta(0):
        raise ValueError('Expected UTC timestamp')
    return value


def verified(record, start, end):
    """A dated positive certification is required. Missing events alone never suffice."""
    return (record['split_free'] == 'yes' and record['source'].strip()
            and date.fromisoformat(record['from_date']) <= start - timedelta(days=30)
            and date.fromisoformat(record['through_date']) >= end.date()
            and start <= stamp(record['verified_at_utc']).date() == end.date()
            and stamp(record['verified_at_utc']) <= end)


def compare(current, histories, certificates):
    pairs = {}
    for old in histories:
        seen = set()
        for r in old:
            if check(r) != 'CHECKED':
                continue
            key = r['ticker'], r['period_end']
            if key in seen:
                raise ValueError('Duplicate old quarter ' + str(key))
            seen.add(key)
            pairs.setdefault(key, []).append(r)
    for r in current:
        if r['period'] != '0q':
            continue
        qa = check(r)
        key = r['ticker'], r['period_end']
        row = {k:r[k] for k in ('ticker','period_end','observed_at_utc','eps')}
        row.update(prior_utc='',prior_eps='',days='',revision='',audit=qa)
        if qa == 'CHECKED':
            end = stamp(r['observed_at_utc'])
            options = []
            for before in pairs.get(key, []):
                if any(r[k] != before[k] for k in ('currency','methodology')):
                    continue
                start = stamp(before['observed_at_utc'])
                span = (end.date() - start.date()).days
                if 25 <= span <= 35:
                    options.append((abs(span-30),start,span,before))
            if not options:
                row['audit'] = 'NO_COMPARABLE_BASE'
            else:
                # Ties favor earlier data, never the larger change in EPS.
                _, start, span, before = min(options,key=lambda x:x[:2])
                row.update(prior_utc=before['observed_at_utc'],prior_eps=before['eps'],days=span)
                cert = certificates.get(r['ticker'])
                if not cert or not verified(cert,start.date(),end):
                    row['audit'] = 'SPLIT_UNVERIFIED_OR_PRESENT'
                else:
                    row.update(revision=float(r['eps'])/float(before['eps'])-1,audit='PAIRED')
        yield row


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('current',type=Path)
    parser.add_argument('older',nargs='*',type=Path)
    parser.add_argument('--certificates',type=Path,help='CSV of verified split coverage')
    parser.add_argument('--output',type=Path,default=Path('pairs.csv'))
    opts=parser.parse_args()
    now = load_frozen(opts.current)
    counts = Counter((r['period'],check(r)) for r in now)
    print('Basic row checks by period')
    for key,count in sorted(counts.items()):
        print(*key,count)
    selected = [r for r in now if r['period']=='0q' and check(r)=='CHECKED' and r['rev30']]
    print('30-day retrospective values passing basic checks',len(selected))
    if opts.older:
        certs = {}
        if opts.certificates:
            with opts.certificates.open() as f:
                for r in csv.DictReader(f):
                    if r['ticker'] in certs:
                        raise ValueError('Duplicate certification')
                    certs[r['ticker']] = r
        older = [load_frozen(p) for p in opts.older]
        if any(max(stamp(r['observed_at_utc']) for r in old) >=
               min(stamp(r['observed_at_utc']) for r in now) for old in older):
            raise ValueError('Baseline snapshot must precede current snapshot')
        rows = list(compare(now,older,certs))
        with opts.output.open('x') as output:
            writer = csv.DictWriter(output,fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
        print(opts.output,Counter(r['audit'] for r in rows))


if __name__ == '__main__':
    main()
