"""EDGAR index checks may reduce requests, never change filing dates or earnings."""

import gzip
import hashlib
import json
from datetime import date
from urllib.error import HTTPError

import pytest

from app import edgar_daily, filing_index

FRIDAY = "2026-12-11"
MONDAY = "2026-12-14"


def feed(day, cik, *, form="10-Q", filed=None):
    dt = date.fromisoformat(day)
    name = f"edgar/data/{cik}/0000000001-26-000001.txt"
    stamp = (filed or day).replace("-", "")
    header = (
        "Description:           Daily Index of EDGAR Dissemination Feed\n"
        f"Last Data Received:    {dt:%b} {dt.day}, {dt.year}\n"
        "Comments:\nAnonymous FTP:\n \n"
        "CIK|Company Name|Form Type|Date Filed|File Name\n----------\n"
    )
    line = f"{cik}|Company|{form}|{stamp}|{name}"
    secondary = [{"cik": cik, "formType": form, "dateFiled": stamp, "fileName": name}]
    return (header + line).encode(), json.dumps(secondary).encode()


def docs():
    files = {}
    for d, cik in ((FRIDAY, "1"), (MONDAY, "2")):
        tag = d.replace("-", "")
        files[f"master.{tag}.idx"], files[f"index.{tag}.json"] = feed(
            d, cik, form="6-K" if d == FRIDAY else "10-K/A", filed=FRIDAY
        )
    files["index.json"] = json.dumps(
        {"directory": {"item": [{"name": n, "size": "1 KB"} for n in files]}}
    ).encode()
    return files


def run(monkeypatch, root, files):
    ids = {f"ST{i}": i for i in range(1, 16)}
    records = {
        symbol: {
            "cik": cik,
            "checked": FRIDAY,
            "events": [],
            "reports": [["2026-09-30", "2026-11-07", "10-Q"]],
        }
        for symbol, cik in ids.items()
    }
    records["ST3"]["cik"] = 333
    records["ST4"].pop("events")
    records["ST5"]["checked"] = "2026-12-10"
    records["ST6"]["direct_checked"] = "2026-12-07"
    records["ST7"]["direct_checked"] = "2026-12-09"
    path = root / "filing-dates.json"
    path.write_text(json.dumps(records))
    fetched = []

    def read(url, _):
        if isinstance(files, Exception):
            raise files
        return files[url.split("/")[-1]]

    def direct(cik, *_):
        fetched.append(cik)
        return [["2026-10-31", MONDAY, "10-Q"]]

    monkeypatch.setattr(filing_index, "download", read)
    monkeypatch.setattr(filing_index, "filing_dates", direct)
    monkeypatch.setattr(filing_index, "pace", lambda: None)
    monkeypatch.setattr(filing_index, "history_dir", lambda: root)
    output = filing_index.refresh_index(ids, ids, MONDAY)
    assert json.loads(path.read_text()) == output
    return sorted(fetched), {t: output.get(t) for t in ids}


def test_unchanged_issuers_only_after_full_dual_index_check(tmp_path, monkeypatch):
    fetched, records = run(monkeypatch, tmp_path, docs())
    assert fetched == [1, 2, 3, 4, 5, 6]
    assert records["ST1"]["reports"][0][1] == MONDAY
    assert records["ST2"]["reports"][0][1] == MONDAY
    assert records["ST3"]["cik"] == 3
    assert records["ST7"]["direct_checked"] == "2026-12-09"
    for i in range(7, 16):
        record = records[f"ST{i}"]
        assert record["checked"] == MONDAY
        assert record["reports"] == [["2026-09-30", "2026-11-07", "10-Q"]]
        assert record["events"] == []
    dest = tmp_path / "sources/edgar/daily"
    (signed,) = dest.glob("*.json.gz")
    raw = gzip.decompress(signed.read_bytes())
    assert hashlib.sha256(raw).hexdigest() == records["ST8"]["index_sha256"]
    proof = json.loads(raw)
    assert proof["unchanged"] == {f"ST{i}": str(i) for i in range(7, 16)}
    assert [d["day"] for d in proof["indexes"]] == [MONDAY, FRIDAY]


@pytest.mark.parametrize(
    "damage",
    ["truncated", "size", "missing", "stale", "different", "future", "bad_cik", "429"],
)
def test_failed_checks_never_stamp_carry_forwards(tmp_path, monkeypatch, damage):
    files = docs()
    if damage == "truncated":
        files["master.20261214.idx"] = files["master.20261214.idx"][:-2]
    if damage == "size":
        files["index.json"] = files["index.json"].replace(b"1 KB", b"16 KB")
    if damage == "missing":
        files["index.json"] = b'{"directory":{"item":[]}}'
    if damage == "stale":
        files["master.20261214.idx"] = files["master.20261211.idx"]
    if damage == "different":
        files["index.20261214.json"] = files["index.20261211.json"]
    if damage == "future":
        files["master.20261214.idx"], files["index.20261214.json"] = feed(
            MONDAY, "2", filed="2026-12-15"
        )
    if damage == "bad_cik":
        files["master.20261214.idx"], files["index.20261214.json"] = feed(
            MONDAY, "0002"
        )
    if damage == "429":
        files = HTTPError("https://www.sec.gov/", 429, "limited", None, None)
    fetched, records = run(monkeypatch, tmp_path, files)
    assert fetched == ([] if damage == "429" else list(range(1, 16)))
    assert not (tmp_path / "sources").exists()
    if not fetched:
        assert records["ST3"] is None and records["ST8"]["checked"] == FRIDAY
    assert all(not rec or "index_sha256" not in rec for rec in records.values())


def test_different_quarters_have_separate_manifests():
    seen = []

    def missing(url, limit):
        seen.append(url)
        if url.endswith("QTR3/index.json"):
            return b'{"directory":{"item":[]}}'
        if url.endswith("QTR4/index.json"):
            return b'{"directory":{"item":[{"name":"master.20261001.idx","size":"1 KB"},{"name":"index.20261001.json","size":"1 KB"}]}}'
        return feed("2026-10-01", "2")[int(url.endswith(".json"))]

    assert (
        edgar_daily.verified_days(date(2026, 9, 30), date(2026, 10, 1), missing) is None
    )
    assert seen[-1].endswith("QTR3/index.json")


def test_company_submissions_never_advance_past_the_scanned_session(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(filing_index, "history_dir", lambda: tmp_path)

    def sample(cik, ticker, stop, events):
        events.extend([["2026-12-15", "6-K"], [MONDAY, "6-K"]])
        return [["2026-11-30", "2026-12-15", "10-Q"], ["2026-10-31", MONDAY, "10-Q"]]

    monkeypatch.setattr(filing_index, "filing_dates", sample)
    record = filing_index.refresh_index(["NEW1"], {"NEW1": 10010}, MONDAY)["NEW1"]
    assert record["reports"] == [["2026-10-31", MONDAY, "10-Q"]]
    assert record["events"] == [[MONDAY, "6-K"]]
