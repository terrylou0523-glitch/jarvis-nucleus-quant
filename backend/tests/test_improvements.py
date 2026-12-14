import gzip
import json
from datetime import datetime, timezone
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def test_conclusive_without_irrelevant_fields():
    from app.session_quotes import screen_gaps
    q = dict(regularMarketPrice=20, averageDailyVolume3Month=10000)
    assert screen_gaps(q)==("BELOW_LIQUIDITY",[])
    q.update(averageDailyVolume3Month=100000,marketCap=400000000,epsTrailingTwelveMonths=-1,fiftyDayAverage=25)
    assert screen_gaps(q)==("NO_SIGNAL",[])
    q['epsTrailingTwelveMonths']=1
    assert screen_gaps(q)==("INCOMPLETE_FACTORS",["trailingPE"])


def test_same_print_only_and_conflict(tmp_path):
    from app.session_quotes import restore_fields
    d='2026-12-11'
    (tmp_path/'scans').mkdir()
    now=int(datetime(2026,12,11,21,tzinfo=timezone.utc).timestamp())
    q=dict(regularMarketPrice=12,regularMarketTime=now,currency="USD")
    def write(n,v):
        row=dict(price=12,quote_time=now,currency='USD',market_cap=v)
        panel=dict(date=d,audit=dict(quote_reference_session=d,session_confirmed=True,total_exchange_equities=1,decisions={'A':row}))
        with gzip.open(tmp_path/'scans'/f'{d}T{n}.json.gz','wt') as f:
            json.dump(panel,f)
    write(1,210000000)
    assert not restore_fields({}, {'A':dict(q,currency='HKD')}, d,tmp_path)
    assert not restore_fields({}, {'A':dict(q,regularMarketTime=now-1)}, d,tmp_path)
    assert restore_fields({}, {'A':q.copy()}, d,tmp_path)['A']['marketCap'].endswith('1.json.gz')
    write(2,220000000)
    assert not restore_fields({}, {'A':q}, d,tmp_path)
    assert 'marketCap' not in q


def test_directory_retries_timeout_then_honours_rate_limit(monkeypatch):
    from app import market_scanner as m
    from yfinance.data import YfData
    monkeypatch.setattr(m,'listed_equities',lambda:{str(i):{} for i in range(200)})
    monkeypatch.setattr(m.time,'sleep',lambda _:None)
    monkeypatch.setattr(m.yf,'screen',lambda *a,**kw:dict(total=1,quotes=[dict(symbol='OK',regularMarketTime=1800000000,regularMarketPrice=20)]))
    errors=[TimeoutError(),ValueError('429 Too Many Requests')]
    def fetch(*a,**kw):
        raise errors.pop(0)
    monkeypatch.setattr(YfData,'get_raw_json',fetch)
    r=m.scan_all_us_exchange_equities()
    assert len(r['decisions'])==201
    assert r['quote_repair']['calls']==2 and r['quote_repair']['limited']==1


def test_target_is_excluded_and_peer_metric_is_isolated():
    from app.market_policy import peer_sample
    ref={'members':{str(i):['Software',i+10] for i in range(5)}}
    def sample(sector='Information Technology'):
        return peer_sample(ref,dict(ticker='0',gics_sector=sector,gics_industry='software - Infrastructure'))
    assert sample()==dict(count=4,median=None)
    ref['members']['5']=['Software',100.0]
    assert sample()==dict(count=5,median=13)
    assert sample('Real Estate')==dict(count=0,median=None)


def test_public_research_priority_and_missing_evidence(monkeypatch):
    from app import public_sources as sources
    from app.ai_analyst import _filing_memo
    day="2026-12-11"
    q=[dict(ticker=t,gate_status='PASS',quote_date=day,resonance_score=i) for i,t in enumerate(['A','B','C','D','AAPL','../A'])]
    ix={r['ticker']:dict(cik=12,checked=day) for r in q}
    assert list(sources.research_candidates(q,ix,day))==['D','C','B']
    monkeypatch.setattr(sources,'download',lambda *args:b'{"tickers":["B"]}')
    assert sources.filing_evidence('D',day,12)==[]
    text, citations=_filing_memo(json.dumps({'analysis':'競爭激烈','moat':'毫無競爭對手'}),[])
    assert not citations and '毫無競爭對手' not in text


def test_paired_validation_is_forward_and_blocks_bad_evidence():
    from app.strategy_review import paired_review
    from datetime import date,timedelta

    def portfolio(n,pace):
        curve=[[(date(2026,1,1)+timedelta(days=i)).isoformat(),100+i*pace-(1 if i%2 else 0)] for i in range(n+1)]
        return dict(curve_pts=curve,strategy_mode="MOM_12_2",closed_count=31,
                    trade_ledger=[dict(trade_date=curve[-1][0],action='SELL_EXIT')])

    a,b=portfolio(251,.08),portfolio(251,.02)
    assert paired_review(a,b,a,b)['reasons']==['SESSIONS']
    a,b=portfolio(252,.08),portfolio(252,.02)
    check=paired_review(a,b,a,b)
    assert check['status']=='REVIEW' and check['holdout_sessions']==63
    assert check['holdout_gain_pp']>0
    assert paired_review(a,b,a,dict(b,missing_marks=[['x','A']]))['status']=='DATA_HOLD'
    assert paired_review(a,b,b,a)['meets_research_thresholds'] is False
    assert paired_review(a,b,a,dict(b,trade_ledger=[]))['reasons']==['HOLDOUT_EXITS']
    assert paired_review(a,dict(b,closed_count=0),a,b)['reasons']==['CLOSED_TRADES']
    assert paired_review(a,b,b,portfolio(251,.08))['status']=='DATA_HOLD'
    b['curve_pts'][-1][1]=float("nan")
    assert paired_review(a,b,a,b)['status']=='DATA_HOLD'
