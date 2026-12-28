"""Use EDGAR's two completed daily indexes to avoid unchanged issuer lookups."""

from __future__ import annotations

import gzip
import hashlib
import json
import re
from collections import Counter
from datetime import date, timedelta
from pathlib import Path

BASE = "https://www.sec.gov/Archives/edgar/daily-index"
LIMIT = 16_000_000


def previous_weekday(day):
    prior = day - timedelta(days=1)
    while prior.weekday() >= 5:
        prior -= timedelta(days=1)
    return prior


def check_feed(day, master, index):
    """Account for late postings and duplicate accessions, not just new reports."""
    rows = master.decode("latin1").splitlines()
    if (
        len(rows) <= 7
        or not rows[0].endswith("Daily Index of EDGAR Dissemination Feed")
        or not rows[1].startswith("Last Data Received:")
        or rows[1].split(":", 1)[1].strip() != f"{day:%b} {day.day}, {day.year}"
        or rows[5].strip() != "CIK|Company Name|Form Type|Date Filed|File Name"
    ):
        raise ValueError("Missing dated SEC daily index")
    listed = Counter()
    for row in rows[7:]:
        cik, _, form, filed, name = row.split("|")
        if (
            not re.fullmatch(r"[1-9][0-9]{0,9}", cik)
            or not form.strip()
            or not re.fullmatch(r"[0-9]{8}", filed)
            or date.fromisoformat(filed) > day
            or not re.fullmatch(
                rf"edgar/data/{cik}/[0-9]{{10}}-[0-9]{{2}}-[0-9]{{6}}\.txt", name
            )
        ):
            raise ValueError("Invalid EDGAR filing")
        listed[cik, form, filed, name] += 1
    secondary = Counter(
        (r["cik"], r["formType"], r["dateFiled"], r["fileName"])
        for r in json.loads(index)
    )
    if not listed or listed != secondary:
        raise ValueError("EDGAR daily indexes disagree")
    return {cik for cik, *_ in listed}, sum(listed.values())


def verified_days(start, day, get):
    """Check the prior day too, as the previous scan can predate late filings."""
    issuers = set()
    evidence = []
    directories = {}
    # SEC announcement 2026-12-15. NYSE traded Dec 24, EDGAR did not.
    # https://www.sec.gov/submit-filings/edgar-news-announcements/edgar-will-be-closed-dec-24-2026-dec-25-2026
    closed = {date(2026, 12, 24), date(2026, 12, 25)}
    while day in closed:
        day = previous_weekday(day)
    while start in closed or start >= day:
        start = previous_weekday(start)
    for target in (day, start):
        url = f"{BASE}/{target.year}/QTR{(target.month - 1) // 3 + 1}/"
        if url not in directories:
            directory = json.loads(get(url + "index.json", 2_000_000))
            directories[url] = {
                r["name"]: r["size"] for r in directory["directory"]["item"]
            }
        names = (f"master.{target:%Y%m%d}.idx", f"index.{target:%Y%m%d}.json")
        sizes = directories[url]
        if not all(n in sizes for n in names):
            # The daily index generally appears well after the market closes.
            return None
        files = []
        hashes = {}
        for name in names:
            raw = get(url + name, LIMIT)
            if sizes[name] != f"{(len(raw) + 1023) // 1024} KB":
                raise ValueError("Truncated or inconsistent SEC daily file")
            files.append(raw)
            hashes[name] = hashlib.sha256(raw).hexdigest()
        changed, count = check_feed(target, *files)
        issuers.update(changed)
        evidence.append({"day": target.isoformat(), "records": count, "sha256": hashes})
    return issuers, evidence


def confirm_unchanged(root: Path, session, todo, data, ciks, get):
    """Confirm exact issuer identity and every intervening SEC business day.

    Never carry an issuer through a filing, a missing day or an incomplete
    submission history. Force a fresh company submission at least weekly.
    """
    day = date.fromisoformat(session)
    before = previous_weekday(day)
    if day == date(2026, 12, 28):
        before = date(2026, 12, 24)  # Last NYSE session before Christmas.
    candidates = {}
    for ticker in todo:
        row = data.get(ticker, {})
        direct = row.get("direct_checked", row.get("checked"))
        if (
            day.weekday() < 5
            and row.get("checked") == before.isoformat()
            and isinstance(row.get("reports"), list)
            and row["reports"]
            and all(end <= filed <= row["checked"] for end, filed, _ in row["reports"])
            and isinstance(row.get("events"), list)
            and all(filed <= row["checked"] for filed, _ in row["events"])
            and re.fullmatch(r"[1-9][0-9]{0,9}", str(ciks.get(ticker)))
            and str(ciks[ticker]) == str(row.get("cik"))
            and (day - timedelta(days=7)).isoformat() < direct <= before.isoformat()
        ):
            candidates[ticker] = str(ciks[ticker])
    # Prefer individual calls if they would cost less than two daily indexes.
    if len(candidates) <= 6:
        return
    verified = verified_days(before, day, get)
    if not verified:
        return
    changed, evidence = verified
    confirmed = {t: cik for t, cik in candidates.items() if cik not in changed}
    if not confirmed:
        return
    proof = {"session": session, "indexes": evidence, "unchanged": confirmed}
    raw = json.dumps(proof, sort_keys=True, separators=(",", ":")).encode()
    digest = hashlib.sha256(raw).hexdigest()
    folder = root / "sources" / "edgar" / "daily"
    folder.mkdir(exist_ok=True, parents=True)
    path = folder / f"{session}-{digest}.json.gz"
    path.write_bytes(gzip.compress(raw, mtime=0))
    for ticker in confirmed:
        row = data[ticker]
        data[ticker] = {
            **row,
            "direct_checked": row.get("direct_checked", row["checked"]),
            "checked": session,
            "index_sha256": digest,
        }
