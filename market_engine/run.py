"""Read-only market calculations. No broker, account or journal access."""
import datetime as dt
import hashlib, io, math, subprocess
from urllib.request import Request, urlopen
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
            if not t.tail(200).index.equals(cal.sessions_in_range(cal.session_offset(day,-199),day)):
                raise ValueError('missing ETF session')
            if not all(math.isfinite(v) and v>0 for v in t.tail(200).close):
                raise ValueError('invalid ETF prices')
            bars=t.tail(63)
            if not ((bars.low>0)&(bars.low<=bars.close)&(bars.close<=bars.high)&(bars.high<100000)).all():
                raise ValueError('invalid ETF bars')
            tech=m.tech(t)
            result[symbol]={k:tech[k] for k in ('MA20/50/200','價格行為','Fibo 38.2/50/61.8')}
        except (OSError,ValueError,KeyError,IndexError):result['missing'].append(symbol)
    try:
        result['breadth_pct'], result['breadth_source'] = breadth(day)
    except (OSError, ValueError, KeyError, TypeError):
        result['missing'].append('breadth')
    return result


def breadth_values(raw, day):
    table = pd.read_csv(io.BytesIO(raw), index_col='Date', parse_dates=True)
    if not table.index.is_unique or not table.index.is_monotonic_increasing:
        raise ValueError('ambiguous breadth sessions')
    values = [float(table.loc[day, col]) for col in ('Breadth_Index_Raw', 'Breadth_50_Index_Raw')]
    if not all(0 <= value <= 1 for value in values):
        raise ValueError('invalid breadth')
    return [round(100 * value, 2) for value in values]


def fetch_public(url):
    with urlopen(Request(url, headers={'Cache-Control': 'no-cache'}), timeout=15) as response:
        return response.read(15_000_000)


def breadth(day):
    try:
        return breadth_values(Path('cache/breadth_detail.csv').read_bytes(), day), 'daily CSV'
    except (OSError, ValueError, KeyError, TypeError):
        # The same publisher may have deployed the new CSV since our first GET.
        # Never infer a missing date from a different day or an aggregate summary.
        url = m.SOURCES['breadth_detail.csv']
        manifest = json.loads(fetch_public(url.rsplit('/', 1)[0] + '/validation.json'))
        if (manifest['status'] != 'PASS' or
                manifest['latest_market_date'] != manifest['expected_market_date'] or
                dt.date.fromisoformat(manifest['latest_market_date']) < day.date()):
            raise ValueError('breadth publication not ready')
        digest = manifest['sha256']['market_breadth_data.csv']
        if not isinstance(digest, str) or len(digest) != 64 or not all(c in '0123456789abcdef' for c in digest):
            raise ValueError('invalid breadth digest')
        raw = fetch_public(url + '?revision=' + digest)
        if hashlib.sha256(raw).hexdigest() != digest:
            raise ValueError('breadth revision mismatch')
        return breadth_values(raw, day), 'verified daily CSV refresh'


def due(now, slot):
    """Choose by actual XNYS wall time. A delayed cron is only a wake-up."""
    now = now.astimezone(m.ET)
    today = pd.Timestamp(now.date())
    latest = cal.date_to_session(today, direction='previous')
    end = cal.session_close(latest).tz_convert(m.ET)
    closed = latest if now >= end else cal.previous_session(latest)
    if slot == 'CHECK':
        return [task(closed, 'CHECK', closed, now)]
    if slot not in ('AUTO', 'OPEN', 'CLOSE', 'EARLY'):
        raise ValueError('unknown slot')
    if slot == 'OPEN' and latest != today:
        raise ValueError('outside requested XNYS session')
    tasks = []
    start = cal.session_open(latest).tz_convert(m.ET)
    if slot in ('AUTO', 'OPEN') and now >= start + dt.timedelta(minutes=1):
        if latest == today or now - end <= dt.timedelta(hours=36):
            tasks.append(task(latest, 'OPEN', cal.previous_session(latest), start + dt.timedelta(minutes=1)))
    close_time = cal.session_close(closed).tz_convert(m.ET)
    close_trigger = close_time + dt.timedelta(minutes=3)
    if slot == 'AUTO':
        close_due = close_trigger <= now <= close_time + dt.timedelta(hours=36)
    else:
        close_due = slot in ('EARLY', 'CLOSE') and plan(now, slot) is not None
    if close_due:
        tasks.append(task(closed, 'CLOSE', closed, close_trigger))
    if not tasks and slot != 'AUTO':
        raise ValueError('outside requested XNYS session')
    return tasks


def task(day, slot, asof, scheduled):
    return dict(id=f'{day.date()}-{slot}', session=str(day.date()), slot=slot,
                asof=str(asof.date()), scheduled_et=scheduled.isoformat(timespec='seconds'))


def github(path):
    # gh only sees a fixed repository endpoint. Quote downloads use a separate
    # step with no GH_TOKEN. A failed receipt lookup must not look like zero hits.
    repo = os.environ['GITHUB_REPOSITORY']
    response = subprocess.check_output(
        ['gh', 'api', f'repos/{repo}/actions/{path}'], timeout=15, stderr=subprocess.DEVNULL)
    return json.loads(response)


def recorded(item):
    if item['slot'] == 'CHECK':
        return None
    outcomes = ['complete', 'late', 'missed'] if item['slot'] == 'OPEN' else ['complete']
    for outcome in outcomes:
        name = f"v62-{item['id']}-{outcome}"
        page = github('artifacts?per_page=100&name=' + name)
        if page['total_count'] != len(page['artifacts']):
            raise ValueError('incomplete receipt listing')
        for artifact in page['artifacts']:
            if artifact['name'] != name or artifact['expired'] or artifact['size_in_bytes'] <= 0:
                continue
            source = artifact.get('workflow_run') or {}
            if (source.get('head_branch') != 'main' or
                    str(source.get('head_repository_id')) != os.environ['GITHUB_REPOSITORY_ID']):
                continue
            run = github(f"runs/{int(source['id'])}")
            if (run['path'] == '.github/workflows/v62-market.yml' and
                    run['event'] in ('schedule', 'workflow_dispatch') and run['head_branch'] == 'main'):
                # A different slot can have failed the same workflow run.
                return outcome
    return None


def prepare(now, slot):
    pending = []
    for item in due(now, slot):
        prior = recorded(item)
        if prior:
            print(f"V62_DEDUP {item['id']} prior={prior} now={now.isoformat()}")
            if slot != 'AUTO' and (prior != 'complete' or timing(item, now) == 'missed'):
                raise ValueError('OPEN was late or missed')
        else:
            pending.append(item)
    return pending


def timing(item, finished):
    if item['slot'] == 'CHECK':
        return 'check'
    if item['slot'] == 'OPEN':
        day = pd.Timestamp(item['session'])
        if finished >= cal.session_close(day):
            return 'missed'
        if finished >= cal.session_open(day) + dt.timedelta(minutes=30):
            return 'late'
    scheduled = dt.datetime.fromisoformat(item['scheduled_et'])
    return 'retry' if finished >= scheduled + dt.timedelta(minutes=20) else 'first_window'


def research(day):
    cwd = Path.cwd()
    try:
        with tempfile.TemporaryDirectory() as work:
            os.chdir(work)
            Path('cache').mkdir()
            with concurrent.futures.ThreadPoolExecutor(4) as pool:
                list(pool.map(download, m.SOURCES))
            return compute(day)
    finally:
        os.chdir(cwd)


def emit(row):
    line = json.dumps(row, ensure_ascii=False, allow_nan=False)
    label = 'RESULT' if row['status'] == 'complete' else row['status'].upper()
    print('V62_' + label + ' ' + line)
    if os.getenv('GITHUB_STEP_SUMMARY'):
        with open(os.environ['GITHUB_STEP_SUMMARY'], 'a') as f:
            f.write('~~~json\n' + line + '\n~~~\n')


def receipt(row, folder, output):
    # Only timing and identifiers persist. No quotes, inputs or credentials.
    keys = ('id', 'asof', 'status', 'scheduled_et', 'started_et', 'finished_et', 'lag_seconds')
    name = f"v62-{row['id']}-{row['status']}"
    (folder / (name + '.json')).write_text(json.dumps({k: row[k] for k in keys}))
    print(row['slot'].lower() + '_receipt=' + name, file=output)


def retry_research(day, delay=time.sleep):
    """One bounded recovery for a failed source. Never mix partial snapshots."""
    try:
        result = research(day)
    except (OSError, TimeoutError):
        result = None
    if result is not None and not result.get("missing"):
        return result
    print("V62_RETRY source incomplete, retrying the same session once")
    delay(35)
    return research(day)


def execute(tasks, clock, folder=None, output=None, recover=False):
    started = clock()
    failed = False
    results = {}
    if not tasks:
        print('V62_IDLE no pending session at', started.isoformat())
    for item in tasks:
        row = {}
        if timing(item, started) != 'missed':
            day = pd.Timestamp(item['asof'])
            if day not in results:
                try:
                    data = retry_research(day) if recover else research(day)
                    if data['asof'] != item['asof']:
                        raise ValueError('wrong session')
                    if not isinstance(data['missing'], list):
                        raise ValueError('missing data status')
                    if not data['missing']:
                        for key in ('SPYM', 'QQQM', 'breadth_pct', 'weekly', 'month'):
                            if not data.get(key):
                                raise ValueError('incomplete result')
                        if len(data['breadth_pct']) != 2 or not all(0 <= v <= 100 for v in data['breadth_pct']):
                            raise ValueError('invalid breadth')
                    json.dumps(data, allow_nan=False)
                    results[day] = data
                except Exception as exc:
                    # Source errors may include request URLs. Report type only.
                    results[day] = {'missing': ['market'], 'reason': type(exc).__name__}
            row = results[day].copy()
        finished = clock()
        window = timing(item, finished)
        slot = item['slot']
        if window == 'missed':
            row = {}
            status = 'missed'
        elif row.get('missing'):
            status = 'partial'
        elif window == 'late':
            status = 'late'
        else:
            status = 'complete'
        scheduled = dt.datetime.fromisoformat(item['scheduled_et'])
        row.update(item, timing=window, status=status, started_et=started.isoformat(timespec='seconds'),
                   finished_et=finished.isoformat(timespec='seconds'),
                   lag_seconds=int((finished - scheduled).total_seconds()))
        emit(row)
        failed |= status != 'complete'
        if slot != 'CHECK' and status != 'partial' and folder is not None:
            receipt(row, folder, output)
    return failed


def now_et():
    return dt.datetime.now(m.ET)


if __name__ == '__main__':
    check()
    if sys.argv[1] == '--execute':
        path = Path(sys.argv[2])
        with open(os.environ['GITHUB_OUTPUT'], 'a') as output:
            failed = execute(json.loads(path.read_text()), now_et, path.parent, output, recover=os.getenv('GITHUB_EVENT_NAME')=='schedule')
            # Upload each valid outcome before failing a mixed run.
            print('failed=' + str(failed).lower(), file=output)
    elif len(sys.argv) == 4 and sys.argv[2] == '--prepare':
        Path(sys.argv[3]).write_text(json.dumps(prepare(now_et(), sys.argv[1])))
    else:
        # Local, read-only one-shot calculation. Does not access GitHub.
        sys.exit(int(execute(due(now_et(), sys.argv[1]), now_et)))
