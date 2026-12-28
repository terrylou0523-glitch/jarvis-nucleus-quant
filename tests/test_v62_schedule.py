"""Offline exchange clock, data quality and GitHub receipt checks."""
import datetime as dt
import hashlib
import io
import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'market_engine'))
import run as engine


def et(value):
    return dt.datetime.fromisoformat(value).replace(tzinfo=engine.m.ET)


def sample(day):
    return dict(asof=str(day.date()), missing=[], SPYM={'ma': [1, 2, 3]},
                QQQM={'ma': [4, 5, 6]}, breadth_pct=[60., 54.87],
                weekly={'狀態': '長樣本研究'}, month=['2026-11', 30])


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    def unexpected(*args, **kwargs):
        pytest.fail('unexpected external IO')
    monkeypatch.setattr(engine, 'research', unexpected)
    monkeypatch.setattr(engine, 'fetch_public', unexpected)
    monkeypatch.setattr(engine.subprocess, 'check_output', unexpected)
    monkeypatch.delenv('GITHUB_STEP_SUMMARY', raising=False)


@pytest.mark.parametrize('utc,previous,offset', [
    ('2026-03-09T13:31:00+00:00', '2026-03-06', '-04:00'),
    ('2026-11-02T14:31:00+00:00', '2026-10-30', '-05:00'),
])
def test_new_york_clock_across_dst(utc, previous, offset):
    now = dt.datetime.fromisoformat(utc)
    opening, = engine.due(now, 'AUTO')
    assert opening['scheduled_et'].endswith('09:31:00' + offset)
    assert opening['asof'] == previous
    assert opening['slot'] == 'OPEN'
    assert not engine.due(now - dt.timedelta(seconds=1), 'AUTO')


@pytest.mark.parametrize('when,slot', [
    ('2026-12-24T13:45', 'CLOSE'),
    ('2026-12-23T13:45', 'EARLY'),
    ('2026-12-25T11:05', 'OPEN'),
    ('2026-12-23T15:59', 'CLOSE'),
    ('2026-12-21T09:29', 'OPEN'),
])
def test_wrong_manual_slot_must_not_pass(when, slot):
    with pytest.raises(ValueError):
        engine.due(et(when), slot)


def test_early_close_retries_only_the_original_session_on_holiday():
    # The 24 Dec breadth file became available after 21:49 NY time on the 25th.
    retry = et('2026-12-25T22:37')
    tasks = engine.due(retry, 'AUTO')
    close, = [item for item in tasks if item['slot'] == 'CLOSE']
    assert close['id'] == '2026-12-24-CLOSE'
    assert close['scheduled_et'] == '2026-12-24T13:03:00-05:00'
    assert close['asof'] == '2026-12-24'
    assert engine.due(et('2026-12-24T13:03'), 'EARLY') == [close]
    assert engine.due(et('2026-12-26T01:01'), 'AUTO') == []


def test_real_delayed_open_does_not_turn_into_a_green_skip(monkeypatch, tmp_path):
    now = et('2026-12-24T15:06:40')
    tasks = engine.due(now, 'OPEN')
    rows = []
    monkeypatch.setattr(engine, 'emit', rows.append)
    output = io.StringIO()
    assert engine.execute(tasks, lambda: now, tmp_path, output)
    assert rows[0]['status'] == 'missed'
    assert rows[0]['lag_seconds'] == 20140
    assert 'open_receipt=v62-2026-12-24-OPEN-missed' in output.getvalue()
    assert 'SPYM' not in rows[0]


@pytest.mark.parametrize('start,end,status,window', [
    ('09:31', '09:45', 'complete', 'first_window'),
    ('09:51', '09:52', 'complete', 'retry'),
    ('09:59', '10:00', 'late', 'late'),
    ('11:03', '11:07', 'late', 'late'),
    ('12:59', '13:00', 'missed', 'missed'),
])
def test_completion_time_controls_status(monkeypatch, start, end, status, window):
    before, after = [et('2026-12-24T' + x) for x in (start, end)]
    rows = []
    monkeypatch.setattr(engine, 'emit', rows.append)
    monkeypatch.setattr(engine, 'research', sample)
    failed = engine.execute(engine.due(before, 'OPEN'), iter([before, after]).__next__)
    assert failed == (status != 'complete')
    assert rows[0]['status'] == status and rows[0]['timing'] == window
    assert rows[0]['id'] == '2026-12-24-OPEN'
    assert rows[0]['asof'] == '2026-12-23'
    assert rows[0]['lag_seconds'] == (after - et('2026-12-24T09:31')).total_seconds()


def test_late_open_never_uses_regular_result_label(monkeypatch, capsys):
    now = et('2026-12-24T11:03')
    monkeypatch.setattr(engine, 'research', sample)
    assert engine.execute(engine.due(now, 'OPEN'), lambda: now)
    log = capsys.readouterr().out
    assert 'V62_LATE ' in log and 'V62_RESULT ' not in log


def test_missed_open_and_successful_close_are_independent(monkeypatch, tmp_path):
    now = et('2026-12-24T17:36')
    monkeypatch.setattr(engine, 'research', sample)
    output = io.StringIO()
    assert engine.execute(engine.due(now, 'AUTO'), lambda: now, tmp_path, output)
    assert output.getvalue().splitlines() == [
        'open_receipt=v62-2026-12-24-OPEN-missed',
        'close_receipt=v62-2026-12-24-CLOSE-complete']
    receipt = json.loads((tmp_path / 'v62-2026-12-24-CLOSE-complete.json').read_text())
    assert receipt['status'] == 'complete'
    assert 'SPYM' not in receipt and 'breadth_pct' not in receipt


def test_open_and_previous_close_share_only_one_calculation(monkeypatch, tmp_path):
    now = et('2026-12-24T09:51')
    calls = []
    monkeypatch.setattr(engine, 'research', lambda day: calls.append(day) or sample(day))
    output = io.StringIO()
    assert not engine.execute(engine.due(now, 'AUTO'), lambda: now, tmp_path, output)
    assert calls == [engine.pd.Timestamp('2026-12-23')]
    assert output.getvalue().splitlines() == [
        'open_receipt=v62-2026-12-24-OPEN-complete',
        'close_receipt=v62-2026-12-23-CLOSE-complete']


@pytest.mark.parametrize('bad', [
    {'missing': ['breadth']}, {'missing': ['SPYM']}, {'missing': None},
    {'asof': '2026-12-01'}, {'QQQM': None}, {'breadth_pct': [0.]},
    {'breadth_pct': [51, float('nan')]}, {'month': [float('inf')]},
])
def test_incomplete_inputs_never_set_receipts(monkeypatch, tmp_path, bad, capsys):
    now = et('2026-12-24T09:51')
    monkeypatch.setattr(engine, 'research', lambda day: sample(day) | bad)
    output = io.StringIO()
    assert engine.execute(engine.due(now, 'AUTO'), lambda: now, tmp_path, output)
    assert not list(tmp_path.iterdir()) and not output.getvalue()
    log = capsys.readouterr().out
    assert log.count('V62_PARTIAL ') == 2 and 'V62_RESULT ' not in log


def test_failed_download_is_retryable_without_logging_request_details(monkeypatch, tmp_path, capsys):
    def error(day):
        raise OSError('sensitive request details')
    monkeypatch.setattr(engine, 'research', error)
    now = et('2026-12-24T13:03')
    assert engine.execute(engine.due(now, 'EARLY'), lambda: now, tmp_path, io.StringIO())
    assert not list(tmp_path.iterdir())
    assert 'sensitive request details' not in capsys.readouterr().out


def test_check_is_not_a_live_receipt(monkeypatch, tmp_path):
    now = et('2026-12-24T09:51')
    monkeypatch.setattr(engine, 'research', sample)
    assert not engine.execute(engine.prepare(now, 'CHECK'), lambda: now, tmp_path, io.StringIO())
    assert not list(tmp_path.iterdir())


def test_github_artifact_lookup_checks_producer_not_workflow_conclusion(monkeypatch):
    monkeypatch.setenv('GITHUB_REPOSITORY', 'example/repo')
    monkeypatch.setenv('GITHUB_REPOSITORY_ID', '77')
    now = et('2026-12-24T17:36')
    names = {'v62-2026-12-24-OPEN-missed', 'v62-2026-12-24-CLOSE-complete'}
    endpoints = []

    def api(command, **options):
        assert command[:2] == ['gh', 'api']
        path = command[2]
        endpoints.append(path)
        if path == 'repos/example/repo/actions/runs/422':
            return json.dumps(dict(path='.github/workflows/v62-market.yml', head_branch='main',
                                   conclusion='failure', event='schedule'))
        assert path.startswith('repos/example/repo/actions/artifacts?per_page=100&name=')
        name = path.split('name=')[1]
        artifacts = []
        if name in names:
            artifacts.append(dict(name=name, id=11, expired=False, size_in_bytes=227,
                                  workflow_run=dict(id=422, head_repository_id=77, head_branch='main')))
        return json.dumps(dict(artifacts=artifacts, total_count=len(artifacts)))

    monkeypatch.setattr(engine.subprocess, 'check_output', api)
    assert not engine.prepare(now, 'AUTO')
    assert len(endpoints) == 6


@pytest.mark.parametrize('bad', ['expired', 'fork', 'branch', 'untrusted_path', 'pull_request', 'partial'])
def test_invalid_receipts_do_not_block_recovery(monkeypatch, bad):
    monkeypatch.setenv('GITHUB_REPOSITORY_ID', '77')
    now = et('2026-12-24T17:36')

    def api(path):
        if path.startswith('runs'):
            return dict(path='other.yml' if bad == 'untrusted_path' else '.github/workflows/v62-market.yml',
                        event='pull_request' if bad == 'pull_request' else 'schedule', head_branch='main')
        artifact = dict(name='partial' if bad == 'partial' else path.split('name=')[1],
                        expired=bad == 'expired', size_in_bytes=200,
                        workflow_run=dict(id=3, head_repository_id=66 if bad == 'fork' else 77,
                                          head_branch='other' if bad == 'branch' else 'main'))
        return dict(total_count=1, artifacts=[artifact])

    monkeypatch.setattr(engine, 'github', api)
    assert engine.prepare(now, 'EARLY') == engine.due(now, 'EARLY')


def test_api_errors_do_not_cause_duplicate_work(monkeypatch):
    monkeypatch.setattr(engine, 'github', lambda path: {'artifacts': [], 'total_count': 101})
    with pytest.raises(ValueError):
        engine.prepare(et('2026-12-24T09:51'), 'OPEN')


CSV = b'Date,Breadth_Index_Raw,Breadth_50_Index_Raw\n2026-12-24,0.6,0.5487\n'


@pytest.mark.parametrize('csv', [
    CSV.replace(b'0.6,', b'nan,'), CSV.replace(b'0.6,', b'1.1,'), CSV.replace(b'0.6,', b'-0.1,'),
    CSV.replace(b'12-24', b'12-23'), CSV + CSV.splitlines(keepends=True)[1],
])
def test_breadth_requires_exact_unique_session_and_both_valid_ratios(csv):
    with pytest.raises((ValueError, KeyError)):
        engine.breadth_values(csv, engine.pd.Timestamp('2026-12-24'))


@pytest.mark.parametrize('state', ['ready', 'stale', 'failed', 'wrong_digest'])
def test_refresh_uses_verified_same_source_only(monkeypatch, tmp_path, state):
    monkeypatch.chdir(tmp_path)
    Path('cache').mkdir()
    Path('cache/breadth_detail.csv').write_bytes(CSV.replace(b'12-24', b'12-23'))
    digest = hashlib.sha256(CSV).hexdigest()
    manifest = dict(status='FAIL' if state == 'failed' else 'PASS',
                    expected_market_date='2026-12-24',
                    latest_market_date='2026-12-23' if state == 'stale' else '2026-12-24',
                    sha256={'market_breadth_data.csv': digest})

    def fetch(url):
        if url.endswith('/validation.json'):
            return json.dumps(manifest).encode()
        assert url == engine.m.SOURCES['breadth_detail.csv'] + '?revision=' + digest
        return b'bad' if state == 'wrong_digest' else CSV

    monkeypatch.setattr(engine, 'fetch_public', fetch)
    date = engine.pd.Timestamp('2026-12-24')
    if state == 'ready':
        assert engine.breadth(date) == ([60.0, 54.87], 'verified daily CSV refresh')
    else:
        with pytest.raises(ValueError):
            engine.breadth(date)


@pytest.mark.parametrize('partial',[False,True])
def test_bounded_source_recovery_never_joins_partial_sessions(monkeypatch,partial):
    day=engine.pd.Timestamp('2026-12-24')
    seen=[]
    def attempt(stamp):
        seen.append(stamp)
        if len(seen)==1:
            if not partial:
                raise TimeoutError()
            return {'missing':['SPYM'],'stale':True}
        return sample(stamp)
    monkeypatch.setattr(engine,'research',attempt)
    delays=[]
    assert engine.retry_research(day,delays.append)==sample(day)
    assert delays==[35] and seen==[day,day]
    assert engine.retry_research(day,delays.append)==sample(day)
    assert delays==[35] and seen==[day]*3
