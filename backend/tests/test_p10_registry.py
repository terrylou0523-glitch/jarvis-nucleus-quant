"""The previous session is never a source of verified identities."""

import hashlib
from datetime import date, timedelta

import pytest

from app.p10_market import filing_quarters, read_cache, write_cache
from app.p10_registry import _digest, resolve
from app.p10_tracking import when

DAY = "2026-12-14"
CLOSE = when(DAY)[0]
NOW = CLOSE + timedelta(minutes=30)
IDS = {f"S{i}": i for i in range(1, 502)}
DATES = {str(key): "2026-11-12" for key in IDS.values()}
ROWS = [
    {
        "quarter": f"{yr}Q{q}",
        "current": True,
        "sha256": hashlib.sha256(str(q).encode()).hexdigest(),
        "checked": DAY
        if end > date.fromisoformat(DAY)
        else (end + timedelta(days=2)).isoformat(),
    }
    for yr, q, end in filing_quarters(DAY)
]


def save(root):
    result = resolve(root, DAY, NOW, CLOSE, IDS, DATES, ROWS)
    assert result == (IDS, DATES, ROWS, IDS, {})
    path = root / "issuers" / "latest.json.gz"
    assert path.is_file()
    return path


def test_registry_recheck_keep_real_age_and_latest_live_identity(tmp_path):
    path = save(tmp_path)
    before = path.read_bytes()
    ids, dates, rows, verified, info = resolve(
        tmp_path, DAY, NOW + timedelta(minutes=5), CLOSE, {}, {}, []
    )
    assert (ids, dates, rows, verified) == (IDS, DATES, ROWS, IDS)
    assert info["issuer_session"] == DAY and info["issuer_observed"] == NOW.isoformat()
    assert path.read_bytes() == before
    live = dict(IDS, S1=9000)
    out = resolve(tmp_path, DAY, NOW + timedelta(hours=1), CLOSE, live, {}, [])
    assert out[0] == out[3] == live
    # On the following session the whole roster is still screened for a preview.
    # The identity map made available to the ledger must stay empty.
    nxt = "2026-12-15"
    ids, _, sources, verified, info = resolve(
        tmp_path, nxt, when(nxt)[0], when(nxt)[0], {}, {}, []
    )
    assert ids == IDS and not sources[-1]["current"] and sources[-1]["reference"] == DAY
    assert not verified and not info and path.read_bytes() == before


@pytest.mark.parametrize(
    "case",
    [
        "truncated",
        "checksum",
        "old_dates",
        "future_dates",
        "issued_later",
        "no_hash",
        "no_quarter",
        "wrong_quarter",
        "early",
        "noncurrent",
        "empty",
        "partial",
        "bad_symbol",
        "cik",
        "moved",
    ],
)
def test_corrupt_and_future_records_do_not_enable_any_fill(tmp_path, case):
    path = save(tmp_path)
    row = read_cache(path)
    if case == "truncated":
        path.write_bytes(path.read_bytes()[:10])
    elif case == "checksum":
        row["issuers"]["S1"] = 9999
        write_cache(path, row)
    else:
        row.pop("sha256")
        if case == "old_dates":
            row["dates"]["1"] = "2025-12-01"
        elif case == "future_dates":
            row["dates"]["1"] = DAY
        elif case == "issued_later":
            row["observed"] = (NOW + timedelta(seconds=2)).isoformat()
        elif case == "early":
            row["observed"] = (CLOSE - timedelta(minutes=1)).isoformat()
        elif case == "no_hash":
            row["records"][0].pop("sha256")
        elif case == "no_quarter":
            row["records"].pop()
        elif case == "wrong_quarter":
            row["records"][0]["quarter"] = "2026Q2"
        elif case == "noncurrent":
            row["records"][0]["current"] = False
        elif case == "empty":
            row["issuers"] = {}
        elif case == "partial":
            row["dates"] = {"1": "2026-11-10"}
        elif case == "bad_symbol":
            row["issuers"]["a b"] = 8
        elif case == "cik":
            row["issuers"]["S1"] = 0
        elif case == "moved":
            row["day"] = "2026-12-15"
        row["sha256"] = _digest(row)
        write_cache(path, row)
    _, _, source, verified, info = resolve(tmp_path, DAY, NOW, CLOSE, {}, {}, [])
    assert not source[-1]["current"] and not verified and not info


def test_partial_filing_revision_cannot_be_overridden_by_same_day_cache(tmp_path):
    path = save(tmp_path)
    before = path.read_bytes()
    changed = [dict(ROWS[0], current=False), dict(ROWS[1], sha256="0" * 64), ROWS[2]]
    _, _, rows, verified, info = resolve(tmp_path, DAY, NOW, CLOSE, {}, {}, changed)
    assert not rows[-1]["current"] and not verified and not info
    assert path.read_bytes() == before


def test_never_replace_with_incomplete_or_intraday_registry(tmp_path):
    for now, ids, dates, registry in [
        (NOW, IDS, {}, ROWS),
        (NOW, {}, DATES, ROWS),
        (NOW, IDS, DATES, ROWS[:-1]),
        (CLOSE - timedelta(seconds=1), IDS, DATES, ROWS),
        (NOW, IDS, DATES, [dict(ROWS[0], checked="2026-12-11"), *ROWS[1:]]),
    ]:
        resolve(tmp_path, DAY, now, CLOSE, ids, dates, registry)
        assert not (tmp_path / "issuers" / "latest.json.gz").exists()
