"""Freeze available Yahoo earningsTrend estimates. No backdating or performance test.
Usage: python snapshot.py ../v5/list.csv snapshot.csv
Requires yfinance 1.8.0. Inputs need a Symbol field. All observations first seen at
observed_at_utc. Yahoo 7/30/60/90-day values are retrospective, not earlier vintages.
"""
import argparse
import csv
from datetime import datetime,timezone,date
from hashlib import sha256
import json
import math
from pathlib import Path
import time
import yfinance as yf

def utc(): return datetime.now(timezone.utc).isoformat(timespec='seconds')
def value(record,key):
    x=record.get(key)
    if isinstance(x,dict): x=x.get('raw')
    if isinstance(x,(float,int)) and math.isfinite(x): return x
    return None

def project(ticker,content,observed_at_utc):
    for period in ('0q','+1q'):
        row=dict(ticker=ticker,observed_at_utc=observed_at_utc,period=period,status='MISSING_SERIES')
        if not content.get('trend'):
            yield row
            continue
        matches=[k for k in content['trend'] if k.get('period')==period]
        if len(matches)!=1:
            row['status']='NO_UNIQUE_QUARTER'
            yield row
            continue
        q=matches[0]
        est=q.get('earningsEstimate',{})
        t=q.get('epsTrend',{})
        rev=q.get('epsRevisions',{})
        eps=value(t,'current')
        mean=value(est,'avg')
        method=content.get('defaultMethodology')
        currency=est.get('earningsCurrency')
        analysts=value(est,'numberOfAnalysts')
        row.update(period_end=q.get('endDate'),methodology=method,currency=currency,analysts=analysts,eps=eps,
                   up30=value(rev,'upLast30days'),down30=value(rev,'downLast30days'))
        try: date.fromisoformat(q.get('endDate'))
        except (TypeError,ValueError):row['status']='BAD_PERIOD'
        else:
            if currency!='USD' or t.get('epsTrendCurrency')!='USD':row['status']='CURRENCY'
            elif method not in ('gaap','nongaap'):row['status']='METHOD'
            elif eps is None or mean is None or abs(eps-mean)>1e-5:row['status']='UNMATCHED_EPS'
            elif not analysts or analysts<1:row['status']='NO_ANALYSTS'
            else:row['status']='OK'
        for days in (7,30,60,90):
            x=value(t,f'{days}daysAgo')
            row[f'eps_{days}']=x
            if row['status']=='OK' and x is not None and x>0 and eps>0:
                row[f'rev{days}']=eps/x-1
        yield row

def main():
    arg=argparse.ArgumentParser()
    arg.add_argument('universe',type=Path);arg.add_argument('dest',type=Path)
    args=arg.parse_args()
    symbols=list(dict.fromkeys(r['Symbol'].strip().replace('.','-') for r in csv.DictReader(args.universe.open())))
    fields='ticker observed_at_utc period period_end methodology currency analysts eps eps_7 eps_30 eps_60 eps_90 rev7 rev30 rev60 rev90 up30 down30 status'.split()
    meta=dict(started=utc(),source='Yahoo Finance quoteSummary earningsTrend',yfinance=yf.__version__,
              method='current and next quarter. EPS identity and USD verified for status=OK. Yahoo retrospective values first observed at local fetch time.',universe_sha256=sha256(args.universe.read_bytes()).hexdigest(),
              universe_count=len(symbols))
    blocked=False
    with args.dest.open('x') as file:
        writer=csv.DictWriter(file,fieldnames=fields);writer.writeheader()
        for i,s in enumerate(symbols,1):
            then=time.monotonic()
            status='RATE_HOLD' if blocked else None
            data={}
            if not blocked:
                try:
                    data=yf.Ticker(s)._analysis._fetch_earnings_trend() or {}
                except Exception as exc:
                    status=type(exc).__name__
                    if 'rate' in status.lower() or '429' in str(exc):blocked=True
            stamp=utc()
            for r in project(s,data,stamp):
                if status:r['status']=status
                writer.writerow(r)
            file.flush()
            if i%40==0:print(i,stamp,r['status'],flush=True)
            if not blocked:time.sleep(max(0,.505-(time.monotonic()-then)))
    meta.update(ended=utc(),snapshot_sha256=sha256(args.dest.read_bytes()).hexdigest())
    args.dest.with_suffix('.json').write_text(json.dumps(meta,indent=2))
if __name__=='__main__':main()
