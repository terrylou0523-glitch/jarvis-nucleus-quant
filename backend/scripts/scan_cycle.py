"""Run, validate and publish one Pages sweep. Never replay historical trading days."""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))
from app.scan_clock import plan  # noqa: E402

RECEIPT = "scan-status.json"
CATALOG = "chart-revisions"
CHARTS = "jarvis-charts.json.gz"
MODEL_KEYS = ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "XAI_API_KEY", "GEMINI_API_KEY")


def read_prior(path):
    if not path.is_file():
        return {}
    prior = json.loads(path.read_text())
    if prior.get("format") != 1 or not isinstance(prior.get("scan"), dict):
        raise ValueError("Invalid published scan receipt")
    return prior


def output(key, value):
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a") as f:
            print(f"{key}={value}", file=f)


def report(message):
    print(message, flush=True)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as f:
            print(message, file=f)
            print(file=f)


def check_schedule(prior_file, trigger):
    """An absent first receipt must not prevent the initial publication."""
    prior = read_prior(prior_file)
    decision = plan(datetime.now(UTC), trigger, prior)
    report(
        f"Market window {decision['target_at']} · {trigger} · {decision['reason']}. "
        f"Next target {decision['next_at']}."
    )
    output("run", str(decision["run"]).lower())
    output("ai", str(decision["ai"]).lower())
    return decision


def read_gz(path):
    with gzip.open(path, "rb") as f:
        return json.load(f)


def seal_release(candidate, previous):
    """Keep the main list, all charts and the actual roster tied to one scan."""
    raw = gzip.decompress((candidate / "jarvis-data.json.gz").read_bytes())
    digest = hashlib.sha256(raw).hexdigest()
    full = json.loads(raw)
    main = read_gz(candidate / "jarvis-main.json.gz")
    charts = read_gz(candidate / CHARTS)
    index = json.loads((candidate / "scan-index.json").read_text())
    meta, rows = full["meta"], full["stocks"]
    scan = meta["scan_health"]
    audit = meta["full_market_audit"]
    total, checked = (
        audit["total_exchange_equities"],
        audit["tickers_actually_evaluated"],
    )
    if (
        not rows
        or not 0 < checked <= total
        or len(index) != total
        or audit["full_market_funnel"]["total_evaluated"] != checked
        or any(
            not isinstance(row, list) or not row or not row[0] for row in index.values()
        )
    ):
        raise ValueError("Partial market decision index")
    if (
        scan["session"] != meta["as_of_date"]
        or scan["session"] != scan["expected_session"]
        or scan["session"] != audit.get("quote_reference_session")
    ):
        raise MarketUnavailable("Expected exchange close has not arrived")
    if (
        main["meta"].pop("chart_version") != digest
        or charts["version"] != digest
        or main["meta"] != meta
        or main["stocks"].keys() != rows.keys()
        or charts["charts"].keys() != rows.keys()
        or any(
            {**row, **charts["charts"][symbol]} != rows[symbol]
            for symbol, row in main["stocks"].items()
        )
    ):
        raise ValueError("Split market assets do not match their source")
    if not (candidate / "index.html").is_file() or not (candidate / "history").is_dir():
        raise ValueError("Missing Pages bundle or history")
    # One canonical chart file, plus immutable copies for readers on either
    # side of a CDN change. Git reuses identical blobs across these paths.
    archive = candidate / CATALOG
    archive.mkdir()
    shutil.copyfile(candidate / CHARTS, archive / f"{digest}.json.gz")
    versions = [digest]
    prior = read_prior(previous / RECEIPT)
    older = prior.get("revisions", [])
    if not older and (previous / CHARTS).is_file():
        older = [read_gz(previous / CHARTS).get("version")]
    for i, version in enumerate(older[:2]):
        if (
            not isinstance(version, str)
            or not re.fullmatch("[a-f0-9]{64}", version)
            or version in versions
        ):
            continue
        source = (
            previous / CHARTS if i == 0 else previous / CATALOG / f"{version}.json.gz"
        )
        if source.is_file() and read_gz(source).get("version") == version:
            shutil.copyfile(source, archive / f"{version}.json.gz")
            versions.append(version)
    result = {"format": 1, "scan": scan, "revisions": versions}
    (candidate / RECEIPT).write_text(
        json.dumps(result, separators=(",", ":"), allow_nan=False)
    )
    report(
        f"Checked {total} market decisions · {checked} current quotes · "
        f"{len(rows)} reports · session {scan['session']} · ranking ready {scan['ready']}. "
        f"Attempt {scan['attempt']} · catch-up {scan['catch_up']} · completed {scan['completed_at']}."
    )
    return result


class MarketUnavailable(RuntimeError):
    pass


# A programming error, a bad data schema and an authentication failure should
# fail visibly. Retry temporary transport, rate, missing close or pagination issues.
TEMPORARY = re.compile(
    r"(?:TimeoutError|ConnectionError|ReadTimeout|ConnectTimeout|YFRateLimitError|"
    r"HTTP(?: Error| status)?[ :]+(?:429|50[0234])|Too Many Requests|"
    r"timed? out|temporarily unavailable|temporary failure|connection reset|"
    r"incomplete market pagination|screener pagination stalled|no dated quotes|"
    r"no verified equity closes|no eligible stocks to publish)",
    re.I,
)


def retryable(log):
    # Classify the terminating exception only, not a recoverable provider
    # warning printed earlier by another task.
    tail = [s.strip() for s in log.splitlines() if s.strip()]
    return bool(tail and TEMPORARY.search(tail[-1]))


def build(previous, out, trigger, work, runner=subprocess.run, delay=time.sleep):
    prior = read_prior(previous / RECEIPT)
    decision = plan(datetime.now(UTC), trigger, prior)
    if not decision["run"]:
        report("A newer full-market scan has already covered this window.")
        output("built", "false")
        return
    if out.exists():
        raise ValueError("Refusing to reuse a non-isolated publication directory")
    for attempt in (1, 2):
        # Failed scans must not leave trades, missed fills or observations in
        # a retry. Only the verified provider input cache is shared.
        with tempfile.TemporaryDirectory(dir=work, prefix="sweep-") as temp:
            temp = Path(temp)
            candidate = temp / "pages"
            shutil.copytree(previous / "history", candidate / "history")
            context = temp / "context.json"
            context.write_text(
                json.dumps({"prior": prior, "trigger": trigger, "attempt": attempt})
            )
            env = dict(
                os.environ,
                QUANT_DB_PATH=str(temp / "market.sqlite"),
                SCAN_PENDING_PATH=str(candidate / "history" / "pending.json"),
                JARVIS_SCAN_CONTEXT=str(context),
            )
            if attempt > 1 or not decision["ai"]:
                for name in MODEL_KEYS:
                    env.pop(name, None)
            try:
                run = runner(
                    [
                        sys.executable,
                        str(BACKEND / "scripts" / "build_pages_pwa.py"),
                        "--out-dir",
                        str(candidate),
                        "--batch-limit",
                        "24",
                    ],
                    env=env,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    timeout=1800,
                )
                if run.returncode:
                    if retryable(run.stdout):
                        raise MarketUnavailable(
                            "Upstream data or connection unavailable"
                        )
                    # GitHub masks the job's secrets; do not echo provider payloads.
                    frames = [
                        line
                        for line in run.stdout.splitlines()
                        if line.strip().startswith('File "') and "/backend/" in line
                    ]
                    print("\n".join(frames[-8:]))
                    last = run.stdout.strip().splitlines()[-1:] or [""]
                    cls = re.match(r"[\w.]+(?:Error|Exception)\b", last[0])
                    raise RuntimeError(
                        f"Market build stopped ({cls[0] if cls else run.returncode})"
                    )
                seal_release(candidate, previous)
                shutil.move(str(candidate), str(out))
                output("built", "true")
                return
            except (MarketUnavailable, subprocess.TimeoutExpired) as exc:
                if attempt == 2:
                    raise MarketUnavailable(
                        "No valid release after retry. Prior Pages data retained."
                    ) from exc
                report(
                    "Temporary scan failure. Retrying in 45 seconds from the last published history."
                )
        delay(45)


def command(*args):
    result = subprocess.run(args, capture_output=True, text=True, timeout=150)
    if result.returncode:
        # Do not log authenticated URLs or request headers.
        raise RuntimeError(f"{args[0]} command failed (exit {result.returncode})")
    return result.stdout.strip()


def publish(previous, out, call=command, delay=time.sleep):
    """Fast-forward only. A failed push retries the same checked bytes and commit."""
    receipt = read_prior(out / RECEIPT)
    if not receipt or not receipt.get("revisions"):
        raise ValueError("Unsealed release")
    if not (out / "history").is_dir() or any(p.is_symlink() for p in out.rglob("*")):
        raise ValueError("Untrusted publication tree")
    git = ("git", "-C", str(previous))
    base = call(*git, "rev-parse", "HEAD")
    if call(*git, "branch", "--show-current") != "gh-pages" or call(
        *git, "status", "--porcelain"
    ):
        raise ValueError("Expected a clean gh-pages checkout")
    # Use the original authenticated checkout. No second clone, orphan branch
    # or force push. Keep any unrelated files at the root of the Pages branch.
    for path in previous.iterdir():
        if path.name not in (".git", CATALOG) and not (out / path.name).exists():
            if path.is_dir():
                shutil.copytree(path, out / path.name)
            else:
                shutil.copy2(path, out / path.name)
    stage = (
        "git",
        "-C",
        str(out),
        "--git-dir",
        str((previous / ".git").resolve()),
        "--work-tree",
        str(out.resolve()),
    )
    call(*stage, "add", "-A", "--", ".")
    call(
        *stage,
        "-c",
        "user.name=github-actions[bot]",
        "-c",
        "user.email=41898282+github-actions[bot]@users.noreply.github.com",
        "commit",
        "-m",
        "Publish verified US market sweep and scan status",
    )
    head = call(*git, "rev-parse", "HEAD")
    for pause in (0, 15, 45):
        if pause:
            report(
                f"Publication not confirmed. Rechecking the remote and retrying after {pause} seconds."
            )
            delay(pause)
        try:
            remote = call(
                *git, "ls-remote", "--exit-code", "origin", "refs/heads/gh-pages"
            ).split()[0]
            if remote == head:
                break
            if remote != base:
                raise ValueError(
                    "gh-pages advanced elsewhere. Will not overwrite newer records."
                )
            call(*git, "push", "origin", "HEAD:refs/heads/gh-pages")
            if (
                call(
                    *git, "ls-remote", "--exit-code", "origin", "refs/heads/gh-pages"
                ).split()[0]
                == head
            ):
                break
        except (RuntimeError, subprocess.TimeoutExpired):
            continue
    else:
        raise RuntimeError("Could not verify the published branch after three attempts")
    output("commit", head)
    report(f"Published {head} from one validated bundle.")
    return head


def verify_pages(head, call=command, delay=time.sleep):
    """Repair an interrupted Pages build without repeating market ingestion."""
    repo = f"repos/{os.environ['GITHUB_REPOSITORY']}"
    endpoint = repo + "/pages/builds"
    requests = 0
    for n in range(30):
        try:
            latest = json.loads(call("gh", "api", endpoint + "/latest"))
            matching = latest.get("commit") == head
            if matching and latest.get("status") == "built":
                report(f"Pages confirmed {head}.")
                return
            if (
                requests < 2
                and (not matching or latest.get("status") == "errored")
                and n in (1, 10, 20)
            ):
                # If a different publisher took over, do not dispatch our build.
                remote = call(
                    "gh", "api", repo + "/git/ref/heads/gh-pages", "--jq", ".object.sha"
                )
                if remote != head:
                    raise ValueError(
                        "A newer Pages commit superseded this verification"
                    )
                call("gh", "api", "--method", "POST", endpoint)
                requests += 1
        except (RuntimeError, subprocess.TimeoutExpired):
            pass
        delay(10)
    raise RuntimeError(
        "Pages did not confirm this release. The next check will verify the branch again."
    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("task", choices=("plan", "build", "publish", "verify"))
    args = parser.parse_args()
    work = Path(os.environ["RUNNER_TEMP"])
    previous, out = Path("previous-pages"), Path("dist_pages")
    trigger = os.environ["GITHUB_EVENT_NAME"]
    if args.task == "plan":
        # Only scheduled jobs need a preflight. A push or manual request always
        # builds. Read a small receipt before downloading large research archives.
        marker = work / "published-scan.json"
        marker.unlink(missing_ok=True)
        if trigger == "schedule":
            repo = f"repos/{os.environ['GITHUB_REPOSITORY']}"
            try:
                head = command(
                    "gh", "api", repo + "/git/ref/heads/gh-pages", "--jq", ".object.sha"
                )
                raw = command(
                    "gh",
                    "api",
                    "-H",
                    "Accept: application/vnd.github.raw+json",
                    f"{repo}/contents/{RECEIPT}?ref={head}",
                )
                marker.write_text(raw)
                output("previous", head)
            except (RuntimeError, subprocess.TimeoutExpired):
                # Before the first receipt or during an API outage, check
                # against the actual restored branch again before scanning.
                print(
                    "No preflight receipt available. Checking the restored Pages branch."
                )
        check_schedule(marker, trigger)
    elif args.task == "build":
        build(previous, out, trigger, work)
    elif args.task == "publish":
        publish(previous, out)
    else:
        head = os.environ.get("PUBLISHED") or os.environ.get("PREVIOUS")
        if not head and (previous / ".git").exists():
            head = command("git", "-C", str(previous), "rev-parse", "HEAD")
        if not head or not re.fullmatch("[0-9a-f]{40}", head):
            raise ValueError("No Pages revision supplied")
        verify_pages(head)


if __name__ == "__main__":
    main()
