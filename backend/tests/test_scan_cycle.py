"""Regression tests for the GitHub scheduler, runner, Pages release and charts."""

import json
import subprocess
import sys
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.pages_snapshot import write_snapshot
from app.scan_clock import iso, last_close, parse, plan, receipt, slots
from scripts import scan_cycle as cycle


def moment(text):
    return parse("2026-12-" + text + "Z")


def prior(start, end, ready=True, attempt=1):
    return {
        "format": 1,
        "scan": {
            "started_at": iso(start),
            "completed_at": iso(end),
            "slot_attempt": attempt,
            "ready": ready,
            "last_ready_start": iso(start) if ready else None,
            "last_ready_at": iso(end) if ready else None,
        },
    }


def test_targets_preserve_25_hong_kong_windows_and_do_not_catch_up_on_sunday():
    monday = moment("13T16:00:00")
    week = [t for t in slots(monday) if monday <= t < monday + timedelta(days=7)]
    assert len(week) == 25
    assert week[0].strftime("%a %H:%M") == "Mon 21:00"
    assert [t.strftime("%H:%M") for t in week if t.isoweekday() == 2] == [
        "06:30",
        "08:00",
        "12:00",
        "17:00",
        "21:00",
    ]
    assert week[-1].strftime("%a %H:%M") == "Sat 17:00"
    assert plan(moment("13T02:00:00"), "schedule", {})["reason"] == "outside"
    assert (
        plan(moment("14T10:00:00"), "schedule", {})["next_at"] == "2026-12-14T13:00:00Z"
    )


def test_boundary_checks_use_start_time_not_the_end_of_an_overlapping_job():
    p = prior(moment("15T03:56:00"), moment("15T04:03:00"))
    assert plan(moment("15T04:07:00"), "schedule", p)["run"]
    p = prior(moment("15T04:00:00"), moment("15T04:06:00"))
    for trigger in ("push", "workflow_dispatch"):
        assert plan(moment("15T04:07:00"), trigger, p)["run"]
    assert plan(moment("15T04:37:00"), "schedule", p)["reason"] == "covered"
    assert plan(moment("15T09:00:00"), "schedule", p)["run"]
    assert not plan(moment("15T09:07:00"), "schedule", p)["catch_up"]
    catch = plan(moment("15T13:07:00"), "schedule", p)
    assert catch["catch_up"] and catch["target_at"] == "2026-12-15T13:00:00Z"
    assert catch["next_at"] == "2026-12-15T22:30:00Z"
    assert not catch["ai"]


def test_partial_slot_gets_one_followup_then_reopens_on_next_target():
    p = prior(moment("14T22:37:00"), moment("14T22:46:00"), False)
    missed = plan(moment("14T23:07:00"), "schedule", p)
    assert missed["run"] and missed["catch_up"] and not missed["ai"]
    assert missed["slot_attempt"] == 2
    assert plan(moment("14T22:37:00"), "schedule", {})["ai"]
    p["scan"]["slot_attempt"] = 2
    assert plan(moment("14T23:37:00"), "schedule", p)["reason"] == "partial_limit"
    assert plan(moment("15T00:07:00"), "schedule", p)["run"]


def test_future_and_malformed_receipts_cannot_suppress_a_scan():
    p = prior(moment("15T09:07:00"), moment("15T10:04:00"))
    assert plan(moment("15T09:37:00"), "schedule", p)["run"]
    p["scan"].update(started_at="bad", completed_at="2026-12-15T09:00:00")
    assert plan(moment("15T09:37:00"), "schedule", p)["run"]


def test_calendar_handles_half_day_holiday_dst_and_weekend():
    assert last_close(parse("2026-11-27T17:59:59Z")) == "2026-11-25"
    assert last_close(parse("2026-11-27T18:00:00Z")) == "2026-11-27"
    assert last_close(parse("2026-07-10T20:00:00Z")) == "2026-07-10"
    assert last_close(parse("2026-12-14T20:59:59Z")) == "2026-12-11"
    assert last_close(parse("2026-12-14T21:00:00Z")) == "2026-12-14"


def meta():
    return {
        "scanner_status": {
            "latest_run": {
                "started_at": "2026-12-15T04:08:00Z",
                "completed_at": "2026-12-15T04:12:00Z",
                "universe_scope": "US_FULL_MARKET",
            }
        },
        "as_of_date": "2026-12-14",
        "full_market_audit": {
            "quote_reference_session": "2026-12-14",
            "total_exchange_equities": 2,
            "tickers_actually_evaluated": 1,
            "full_market_funnel": {"total_evaluated": 1},
            "ranking_ready": True,
            "session_confirmed": True,
            "entry_ready": False,
        },
    }


def test_receipt_distinguishes_code_push_from_scheduled_success_and_recovery():
    m = meta()
    scheduled = receipt(m, "schedule", {}, 1, "2026-12-14")
    assert scheduled["last_scheduled_at"] == scheduled["completed_at"]
    m["scanner_status"]["latest_run"].update(
        started_at="2026-12-15T05:20:00Z", completed_at="2026-12-15T05:26:31Z"
    )
    pushed = receipt(m, "push", {"scan": scheduled}, 2, "2026-12-14")
    assert (
        pushed["last_scheduled_at"]
        == scheduled["completed_at"]
        != pushed["completed_at"]
    )
    assert pushed["last_ready_at"] == pushed["completed_at"]
    m["full_market_audit"]["quote_recovery"] = {"source": "previous"}
    degraded = receipt(m, "schedule", {"scan": scheduled}, 1, "2026-12-14")
    assert not degraded["ready"]
    assert degraded["last_scheduled_at"] == scheduled["last_scheduled_at"]
    assert degraded["last_ready_at"] == scheduled["last_ready_at"]
    with pytest.raises(ValueError, match="older market close"):
        receipt(m, "push", {"scan": {"session": "2026-12-15"}}, 1, "2026-12-14")


def bundle(dest, ticker="AAPL", expected="2026-12-14"):
    template = dest.parent / "template"
    template.mkdir(exist_ok=True)
    (template / "index.html").write_text(
        "window.__META__ = {};\nwindow.__STOCKS__ = {};\n"
    )
    (dest / "history").mkdir(parents=True, exist_ok=True)
    (dest / "scan-index.json").write_text(
        json.dumps(
            {
                ticker: ["QUALIFIED", "SCORED", "2026-12-14", 1797282000, None],
                "OLD": ["STALE_QUOTE", None, None, None, None],
            }
        )
    )
    m = meta()
    m["full_market_audit"]["scan_lookup"] = [
        ["QUALIFIED", "SCORED", None, [ticker]],
        ["STALE_QUOTE", None, None, ["OLD"]],
    ]
    m["scan_health"] = receipt(m, "push", {}, 1, expected)
    write_snapshot(
        dest, template, m, {ticker: {"row": {"ticker": ticker}, "bars": [[100]]}}
    )


def test_catalog_bootstrap_from_pre_upgrade_then_roll_over_without_unbounded_growth(
    tmp_path,
):
    p = tmp_path / "initial"
    bundle(p)
    for i in range(4):
        current = tmp_path / str(i)
        bundle(current, f"S{i}")
        result = cycle.seal_release(current, p)
        assert len(result["revisions"]) == min(i + 2, 3)
        assert result["revisions"][1] == cycle.read_gz(p / cycle.CHARTS)["version"]
        for v in result["revisions"]:
            assert (
                cycle.read_gz(current / cycle.CATALOG / f"{v}.json.gz")["version"] == v
            )
        p = current


def test_site_keeps_recent_and_linked_files_without_truncating_the_research_archive(
    tmp_path,
):
    old, candidate = tmp_path / "old", tmp_path / "next"
    bundle(old)
    bundle(candidate)
    (candidate / ".nojekyll").touch()
    scans = candidate / "history/scans"
    scans.mkdir()
    names = [f"2026-12-14T10{i:04d}Z.json.gz" for i in range(28)]
    for n in names:
        (scans / n).write_bytes(n.encode())
    audit = {
        "archive_url": "history/scans/" + names[-1],
        "observation_archive": "history/scans/" + names[0],
        "quote_recovery": {"archive": "history/scans/" + names[1]},
    }
    prior = {"downloads": [[names[2]], [names[3]], [names[4]]]}
    links = cycle.site_downloads(candidate, old, audit, prior)
    config = json.loads((candidate / "_config.yml").read_text())
    assert links == [[names[0], names[1], names[-1]], [names[2]], [names[3]]]
    assert config["include"] == names[:4] + names[-12:]
    assert config["exclude"] == ["history/scans/????-??-??T??????Z.json.gz"]
    assert not (candidate / ".nojekyll").exists()
    assert {p.name: p.read_bytes() for p in scans.iterdir()} == {
        n: n.encode() for n in names
    }


@pytest.mark.parametrize(
    "path",
    [
        "history/scans/2026-12-11T211943Z.json.gz",
        "history/scans/../../.git/config",
        "history/scans/*.json.gz",
        "https://example.org/archive",
    ],
)
def test_never_publish_a_missing_download_or_untrusted_jekyll_rule(tmp_path, path):
    with pytest.raises(ValueError, match="download"):
        cycle.site_downloads(tmp_path, tmp_path, {"archive_url": path}, {})
    assert not (tmp_path / "_config.yml").exists()


@pytest.mark.parametrize("problem", ["partial", "mixed", "late"])
def test_broken_release_does_not_get_a_receipt(tmp_path, problem):
    old, new = tmp_path / "old", tmp_path / "new"
    bundle(old, "OLD")
    bundle(new, expected="2026-12-15" if problem == "late" else "2026-12-14")
    if problem == "partial":
        (new / "scan-index.json").write_text('{"AAPL":["QUALIFIED"]}')
    elif problem == "mixed":
        (new / cycle.CHARTS).write_bytes((old / cycle.CHARTS).read_bytes())
    with pytest.raises((ValueError, cycle.MarketUnavailable)):
        cycle.seal_release(new, old)
    assert not (new / cycle.RECEIPT).exists()


def test_retry_uses_fresh_db_clean_history_and_no_extra_ai_quota(tmp_path, monkeypatch):
    previous, out = tmp_path / "previous", tmp_path / "out"
    (previous / "history").mkdir(parents=True)
    (previous / "history" / "seed").write_text("original")
    monkeypatch.setenv("GEMINI_API_KEY", "only-first-test")
    attempts, delays = [], []

    def runner(args, env, **kwargs):
        target = Path(args[args.index("--out-dir") + 1])
        assert (target / "history" / "seed").read_text() == "original"
        assert not (target / "history" / "fake-trade").exists()
        assert Path(env["SCAN_PENDING_PATH"]).parent == target / "history"
        attempts.append(env["QUANT_DB_PATH"])
        assert json.loads(Path(env["JARVIS_SCAN_CONTEXT"]).read_text())[
            "attempt"
        ] == len(attempts)
        if len(attempts) == 1:
            assert "GEMINI_API_KEY" in env
            (target / "history" / "fake-trade").touch()
            return SimpleNamespace(returncode=1, stdout="TimeoutError: service timeout")
        assert "GEMINI_API_KEY" not in env
        bundle(target)
        return SimpleNamespace(returncode=0)

    cycle.build(previous, out, "push", tmp_path, runner, delays.append)
    assert delays == [45] and len(set(attempts)) == 2
    assert (out / cycle.RECEIPT).exists()
    assert not (previous / "history" / "fake-trade").exists()


@pytest.mark.parametrize(
    ("reason", "expected"),
    [("HTTP 503\nValueError: invalid NaN", 1), ("HTTP Error 429", 2)],
)
def test_bad_code_is_not_retried_and_failed_network_is_bounded(
    tmp_path, reason, expected
):
    previous = tmp_path / "previous"
    (previous / "history").mkdir(parents=True)
    attempts = []

    def runner(*args, **kwargs):
        attempts.append(True)
        return SimpleNamespace(returncode=1, stdout=reason)

    with pytest.raises(RuntimeError):
        cycle.build(
            previous, tmp_path / "out", "push", tmp_path, runner, lambda _: None
        )
    assert len(attempts) == expected
    assert not (tmp_path / "out").exists()


def git(*args):
    return subprocess.check_output(
        ["git", *args], text=True, stderr=subprocess.STDOUT
    ).strip()


def test_transport_retries_same_commit_on_local_bare_remote_and_never_forces(tmp_path):
    origin, prev, out = tmp_path / "bare", tmp_path / "checkout", tmp_path / "out"
    git("init", "--bare", "--initial-branch=gh-pages", origin)
    git("clone", origin, prev)
    bundle(prev, "OLD")
    (prev / "CNAME").write_text("preserve")
    (prev / ".nojekyll").touch()
    git("-C", prev, "add", ".")
    git(
        "-C",
        prev,
        "-c",
        "user.name=test",
        "-c",
        "user.email=test@example.com",
        "commit",
        "-m",
        "prior",
    )
    git("-C", prev, "push", "origin", "HEAD:gh-pages")
    original = git("-C", prev, "rev-parse", "HEAD")
    bundle(out)
    cycle.seal_release(out, prev)
    attempts, delays = [], []

    def simulate(*args):
        if "push" in args:
            assert "--force" not in args
            attempts.append(git("-C", prev, "rev-parse", "HEAD"))
            if len(attempts) == 1:
                raise RuntimeError("temporary remote failure")
            cycle.command(*args)
            raise RuntimeError("connection lost after accepted push")
        return cycle.command(*args)

    head = cycle.publish(prev, out, simulate, delays.append)
    assert attempts == [head, head] and delays == [15, 45]
    assert git("-C", origin, "rev-parse", "HEAD^") == original
    assert git("-C", origin, "show", "HEAD:CNAME") == "preserve"
    assert ".nojekyll" not in git("-C", origin, "ls-tree", "--name-only", "HEAD")
    assert json.loads(git("-C", origin, "show", "HEAD:_config.yml"))["theme"] is None
    assert json.loads(git("-C", origin, "show", "HEAD:scan-status.json"))["format"] == 1


@pytest.mark.parametrize("overwrite", [False, True])
def test_release_cannot_drop_or_overwrite_an_existing_scan(tmp_path, overwrite):
    prev, out = tmp_path / "previous", tmp_path / "next"
    git("init", "--initial-branch=gh-pages", prev)
    bundle(prev, "OLD")
    path = "history/scans/2026-12-11T211943Z.json.gz"
    (prev / path).parent.mkdir()
    (prev / path).write_bytes(b"original")
    git("-C", prev, "add", ".")
    git(
        "-C",
        prev,
        "-c",
        "user.name=test",
        "-c",
        "user.email=test@example.com",
        "commit",
        "-m",
        "prior",
    )
    bundle(out)
    if overwrite:
        (out / path).parent.mkdir()
        (out / path).write_bytes(b"replacement")
    cycle.seal_release(out, prev)
    with pytest.raises(ValueError, match="archived market scan"):
        cycle.publish(prev, out)
    assert git("-C", prev, "show", "HEAD:" + path) == "original"


def test_no_replacement_if_remote_moved(tmp_path):
    prev, out = tmp_path / "before", tmp_path / "after"
    bundle(prev, "OLD")
    bundle(out)
    cycle.seal_release(out, prev)

    def fake(*args):
        assert "push" not in args
        if "rev-parse" in args:
            return "ours"
        if "branch" in args:
            return "gh-pages"
        if "ls-remote" in args:
            return "other"
        return ""

    with pytest.raises(ValueError, match="advanced"):
        cycle.publish(prev, out, fake, lambda _: None)


def test_pages_repair_requires_the_exact_commit(monkeypatch):
    monkeypatch.setenv("GITHUB_REPOSITORY", "test/repo")
    steps = iter(["errored", "errored", "building", "built"])
    posts = []

    def fake(*args):
        if "POST" in args:
            posts.append(1)
            return ""
        if "--jq" in args:
            return "current"
        return json.dumps({"commit": "current", "status": next(steps)})

    cycle.verify_pages("current", fake, lambda _: None)
    assert len(posts) == 1
    with pytest.raises(ValueError, match="superseded"):
        cycle.verify_pages(
            "old",
            lambda *args: (
                "newer" if "--jq" in args else '{"commit":"newer","status":"built"}'
            ),
            lambda _: None,
        )


@pytest.mark.parametrize("lose_first", [False, True])
def test_actual_workflow_crons_cover_every_window_without_rescanning(lose_first):
    import re

    # Match the numeric minute and weekday/range expressions actually in the workflow.
    workflow = (
        Path(__file__).resolve().parents[2]
        / ".github/workflows/daily-scan-and-deploy.yml"
    )
    crons = re.findall(r"- cron: '([^']+)'", workflow.read_text())

    def numbers(expr):
        result = set()
        for part in expr.split(","):
            a, _, b = part.partition("-")
            result.update(range(int(a), int(b or a) + 1))
        return result

    wakes = set()
    monday = moment("14T00:00:00")
    for cron in crons:
        mins, hours, dom, month, days = cron.split()
        assert dom == month == "*"
        for day in numbers(days):
            for hour in numbers(hours):
                for minute in numbers(mins):
                    wakes.add(
                        monday + timedelta(days=day - 1, hours=hour, minutes=minute)
                    )
    p, covered, omitted = {}, [], set()
    for now in sorted(wakes):
        decision = plan(now, "schedule", p)
        if not decision["run"]:
            continue
        target = decision["target_at"]
        if lose_first and target not in omitted:
            omitted.add(target)
            continue
        assert target not in covered
        assert decision["catch_up"] == lose_first
        assert timedelta() < now - parse(target) < timedelta(hours=1)
        covered.append(target)
        p = prior(now, now + timedelta(minutes=8))
    expected = [
        iso(t) for t in slots(monday) if monday <= t < monday + timedelta(days=7)
    ]
    assert covered == expected and len(covered) == 25


def test_real_packaging_and_preflight_guard_dont_need_secrets(tmp_path, monkeypatch):
    folder = tmp_path / "previous"
    folder.mkdir()
    m = prior(moment("15T09:37:00"), moment("15T09:42:00"))
    (folder / cycle.RECEIPT).write_text(json.dumps(m))

    class Fixed:
        @staticmethod
        def now(tz):
            return moment("15T11:07:00")

    monkeypatch.setattr(cycle, "datetime", Fixed)
    outputs = tmp_path / "outputs"
    monkeypatch.setenv("GITHUB_OUTPUT", str(outputs))
    assert not cycle.check_schedule(folder / cycle.RECEIPT, "schedule")["run"]
    cycle.build(
        folder,
        tmp_path / "out",
        "schedule",
        tmp_path,
        lambda *args, **kwargs: pytest.fail("duplicate scan"),
    )
    assert outputs.read_text().splitlines() == ["run=false", "ai=false", "built=false"]
    assert not (tmp_path / "out").exists()


def test_later_incomplete_repeat_cannot_displace_same_session_success(tmp_path):
    old, new = tmp_path / "old", tmp_path / "new"
    bundle(old, "OLD")
    bundle(new)
    valid = receipt(meta(), "push", {}, 1, "2026-12-14")
    (old / cycle.RECEIPT).write_text(json.dumps({"format": 1, "scan": valid}))
    payload = cycle.read_gz(new / "jarvis-data.json.gz")
    payload["meta"]["scan_health"]["ready"] = False
    payload["meta"]["full_market_audit"]["ranking_ready"] = False
    write_snapshot(new, tmp_path / "template", payload["meta"], payload["stocks"])
    with pytest.raises(cycle.MarketUnavailable, match="Incomplete repeat"):
        cycle.seal_release(new, old)
    assert not (new / cycle.RECEIPT).exists()
    valid["session"] = "2026-12-11"
    (old / cycle.RECEIPT).write_text(json.dumps({"format": 1, "scan": valid}))
    assert cycle.seal_release(new, old)["scan"]["ready"] is False


def test_snapshot_lookup_cannot_mix_releases_or_shadow_a_real_symbol():
    index = {"XX-UN": ["QUALIFIED", "DATA_PENDING", "2026-12-14", 1797282000, 3]}
    row = ["QUALIFIED", "DATA_PENDING", 3, ["XX-UN"]]
    good = {"scan_lookup": [row], "listing_aliases": {"XX.U": "XX-UN"}}
    cycle.check_lookup(good, index)
    for bad in (
        {"scan_lookup": None},
        {"scan_lookup": []},
        {"scan_lookup": [row, row]},
        {"scan_lookup": [["QUALIFIED", "DATA_PENDING", 4, ["XX-UN"]]]},
        {"scan_lookup": [["QUALIFIED", "SCORED", 3, ["XX-UN"]]]},
        {"listing_aliases": {"XX.U": "XX-MISSING"}},
        {"listing_aliases": {"XX-UN": "XX-UN"}},
    ):
        with pytest.raises(ValueError):
            cycle.check_lookup({**good, **bad}, index)


def test_window_log_preserves_missed_partial_and_recovered_targets():
    old = prior(moment("14T22:37:00"), moment("14T22:45:00"), False)
    m = meta()
    m["full_market_audit"]["ranking_ready"] = False
    first = receipt(m, "schedule", old, 1, "2026-12-14")
    assert [w["state"] for w in first["windows"]] == ["missed", "partial"]
    assert first["windows"][0]["target_at"] == "2026-12-15T00:00:00Z"
    assert first["catch_up"] and not first["entry_ready"]
    assert plan(moment("15T04:16:00"), "schedule", {"scan": first})["reason"] == "cooldown"
    assert plan(moment("15T04:19:00"), "schedule", {"scan": first})["run"]
    m["scanner_status"]["latest_run"].update(
        started_at="2026-12-15T04:19:00Z", completed_at="2026-12-15T04:26:00Z")
    m["full_market_audit"]["ranking_ready"] = True
    m["macro_brief"] = dict(ai_source="GEMINI_LIVE:example", generated_at="2026-12-15T04:25:00Z",
                            status="LIVE_RESPONSE", brief_markdown="market")
    second = receipt(m, "schedule", {"scan": first}, 1, "2026-12-14")
    assert len(second["windows"]) == 2
    row = second["windows"][-1]
    assert row["state"] == "ready" and row["attempts"] == 2
    assert row["scheduled_at"] == first["completed_at"]
    assert row["scheduled_ready_at"] == second["completed_at"]
    assert second["models"]["provider"] == "Gemini"
    assert first["models"]["provider"] is None
    assert not second["entry_ready"]


def test_unavailable_ai_and_outside_manual_scans_never_get_scheduled_credit():
    m = meta()
    m["macro_brief"] = dict(ai_source="GEMINI_LIVE:example", status="FALLBACK",
                            generated_at="2026-12-15T04:11:00Z", brief_markdown="cached")
    m["scanner_status"]["latest_run"].update(
        started_at="2026-12-13T01:02:00Z", completed_at="2026-12-13T01:22:00Z")
    scan = receipt(m,"push",{},1,"2026-12-14")
    assert scan["models"]["provider"] is None and not scan["models"]["live_response"]
    assert scan["windows"] == [] and not scan["last_scheduled_at"]
