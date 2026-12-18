"""Read-only market calculations. No broker, account or journal access."""
import datetime as dt
import concurrent.futures, json, sys, tempfile, os, time
from pathlib import Path
import exchange_calendars as xc
import pandas as pd
import model as m

cal=xc.get_calendar('XNYS')

def plan(now,slot):
    day=pd.Timestamp(now.astimezone(m.ET).date())
    if not cal.is_session(day):return None
    end=cal.session_close(day).tz_convert(m.ET)
    if slot=='OPEN':
        if not cal.session_open(day)<=now<end:return None
        return cal.previous_session(day)
    if slot not in ('EARLY','CLOSE'):raise ValueError('session')
    if (end.hour==13)!=(slot=='EARLY') or now<end:return None
    return day

def check():
    for date,hour,slot,expected in [
      ('2026-12-17',10,'OPEN','2026-12-16'),
      ('2026-12-17',13,'EARLY',None),
      ('2026-12-17',16,'CLOSE','2026-12-17'),
      ('2026-12-24',13,'EARLY','2026-12-24'),
      ('2026-12-24',16,'CLOSE',None),
      ('2026-12-25',10,'OPEN',None),
      ('2026-03-09',10,'OPEN','2026-03-06'),
      ('2026-12-18',9,'OPEN',None)]:
        v=plan(dt.datetime.fromisoformat(date).replace(hour=hour,tzinfo=m.ET),slot)
        assert (str(v.date()) if v is not None else None)==expected
    print('Calendar tests passed')

def download(k):
    for attempt in range(3):
        if not m.download(k):return
        if attempt<2:time.sleep(8*(attempt+1))
    print('Source unavailable:',k)

def read(fn,key):
    try:return fn(key)
    except FileNotFoundError:return pd.Series(index=pd.DatetimeIndex([]),dtype=float)

def fill_last(symbol,t,day):
    """Add only a missing final session, after checking the adjacent prices."""
    import re
    from urllib.request import urlopen, Request
    url='https://stockanalysis.com/etf/'+symbol.lower()+'/history/'
    with urlopen(Request(url,headers={'User-Agent':'Mozilla/5.0 (V6 public research)'}),timeout=18) as response:
        html=response.read(3000000).decode()
    rows=re.findall(r'<tr\b.*?</tr>',html,re.S)
    if not rows or 'Date Open High Low Close Adj. Close' not in ' '.join(re.sub('<[^>]+>',' ',rows[0]).split()):
        raise ValueError('unrecognized columns')
    prices={}
    for row in rows[1:]:
        cols=' '.join(re.sub('<[^>]+>',' ',row).split()).split()
        if len(cols)!=10:continue
        stamp=pd.Timestamp(dt.datetime.strptime(' '.join(cols[:3]),'%b %d, %Y'))
        if stamp>day:continue
        op,hi,lo,c=map(float,cols[3:7])
        if not 0<lo<=min(op,c)<=max(op,c)<=hi<100000:raise ValueError('invalid bar')
        prices[stamp]=[op,hi,lo,c]
    if t.empty or t.index[-1]!=cal.previous_session(day) or day not in prices:
        raise ValueError('missing session')
    for date in t.index[-3:]:
        if date not in prices or abs(t.loc[date,'close']/prices[date][-1]-1)>.002:
            raise ValueError('inconsistent sources')
    t=t.copy()
    t.loc[day,['open','high','low','close']]=prices[day]
    return t

def compute(day):
    nxt=cal.next_session(day)
    weekly=day.isocalendar()[:2]!=nxt.isocalendar()[:2]
    g=read(m.fred,'SP500').loc[:day]
    q=read(lambda k:m.quote(k).close,'%5EGSPC').loc[:day]
    if (g-q).abs().dropna().tail(60).max()>.1:raise ValueError('index mismatch')
    g=g.combine_first(q)
    hist=m.quote('history').close
    diff=(hist-q).abs().dropna()
    if len(diff)<200 or diff.max()>.11:raise ValueError('index overlap')
    g=g.combine_first(hist).loc[:day]
    v=read(m.fred,'VIXCLS').combine_first(read(lambda k:m.quote(k).close,'VIX')).loc[:day]
    o,n=m.merge_credit(m.fred('BAMLH0A0HYM2'),Path('cache/archive.csv').read_bytes())
    o=o.loc[:day]
    r=m.fred('DGS10').loc[:day]
    if any(day not in s.index for s in (g,v)):raise ValueError('stale index or VIX')
    if min(o.index[-1],r.index[-1])<cal.session_offset(day,-3):raise ValueError('stale macro')
    if len(cal.sessions_in_range(cal.session_offset(day,-252),day).difference(g.index)):raise ValueError('missing recent session')
    week=m.model(g,v,o,r,weekly)
    target=day
    while cal.next_session(target).isocalendar()[:2]==target.isocalendar()[:2]:
        target=cal.previous_session(target)
    if week['狀態']!='長樣本研究' or week['週末']!=str(target.date()):raise ValueError('invalid weekly model')
    result=dict(asof=str(day.date()),weekly=week,month=m.regime(g,nxt.month!=day.month),
                drawdown_pct=round(100*(1-g.iloc[-1]/g.max()),2),oas_overlap=n,
                oas_date=str(o.index[-1].date()),yield_date=str(r.index[-1].date()),missing=[])
    for symbol in ('SPYM','QQQM'):
        try:
            t=m.quote(symbol).loc[:day]
            if not t.empty and t.index[-1]<day:
                t=fill_last(symbol,t,day)
                result[symbol+'_last_source']='Stock Analysis'
            if len(t)<200 or t.index[-1]!=day:raise ValueError('stale')
            tech=m.tech(t)
            result[symbol]={k:tech[k] for k in ('MA20/50/200','價格行為','Fibo 38.2/50/61.8')}
        except (OSError,ValueError,KeyError,IndexError):result['missing'].append(symbol)
    try:
        t=pd.read_csv('cache/breadth_detail.csv',index_col=0,parse_dates=True)
        result['breadth_pct']=[round(float(t.loc[day,k])*100,2) for k in ('Breadth_Index_Raw','Breadth_50_Index_Raw')]
    except (OSError,ValueError,KeyError):result['missing'].append('breadth')
    return result

if __name__=='__main__':
    check()
    slot=sys.argv[1]
    now=dt.datetime.now(m.ET)
    if slot=='CHECK':
        day=cal.date_to_session(pd.Timestamp(now.date()),direction='previous')
        if now < cal.session_close(day):day=cal.previous_session(day)
    else:
        day=plan(now,slot)
    if day is None:
        print('Outside matching NYSE session. No signal.')
        sys.exit()
    with tempfile.TemporaryDirectory() as work:
        os.chdir(work)
        Path('cache').mkdir()
        with concurrent.futures.ThreadPoolExecutor(4) as pool:list(pool.map(download,m.SOURCES))
        row=compute(day)
        row['id']=str(day.date())+'-CHECK' if slot=='CHECK' else str(now.date())+'-'+('OPEN' if slot=='OPEN' else 'CLOSE')
        row['status']='partial' if row['missing'] else 'complete'
        line=json.dumps(row,ensure_ascii=False,allow_nan=False)
        print('V62_RESULT '+line)
        if os.getenv('GITHUB_STEP_SUMMARY'):
            with open(os.environ['GITHUB_STEP_SUMMARY'],'a') as f:f.write('~~~json\n'+line+'\n~~~\n')
        if row['missing']:sys.exit('Incomplete inputs. Retry required.')
