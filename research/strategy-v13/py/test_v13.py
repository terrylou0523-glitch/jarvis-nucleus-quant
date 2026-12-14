import zlib
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest
from edgar13 import unpack
from events13 import rank_lists, timing
from review13 import validate
from trade13 import RULES, schedule


def test_next_close_and_non_session():
    days = np.array(
        ["2020-10-08", "2020-10-09", "2020-10-12", "2020-10-13"], dtype="datetime64[D]"
    )
    a, b = timing(
        days,
        np.array(["2020-10-09", "2020-10-11"], dtype=days.dtype),
        np.array(["2020-10-09", "2020-10-12"], dtype=days.dtype),
    )
    assert list(a) == [0, 1] and list(b) == [2, 3]


def test_weekly_retention_and_change_only():
    row = dict(weekly=True, monthly=False, bull=True, D=list(range(24)))
    p = SimpleNamespace(signals={3: row}, spy=100)
    s = RULES["D08W"]
    assert schedule(p, 3, RULES["D08M"], {}, False) is None
    assert schedule(p, 2, s, {}, False) is None
    hold = dict.fromkeys(range(8, 16), 0.125)
    assert schedule(p, 3, s, hold, True) is None
    hold[16] = hold.pop(8)
    change = schedule(p, 3, s, hold, True)
    assert (
        change[3] == (9, 10, 11, 12, 13, 14, 15, 0) and sum(change[2].values()) == 1.0
    )
    row["bull"] = False
    assert schedule(p, 3, s, hold, True)[2] == {100: 0.25}
    assert schedule(p, 3, s, {100: 0.25}, False) is None


def test_event_eligibility_and_dual_class():
    p = SimpleNamespace(
        days=["2019-01-02"],
        labels=["ABC", "DEF", "XYZ", "Q", "T", "S"],
        groups=pd.DataFrame(columns=["start", "finish", "company", "asset"]),
        last_cik=np.array([1, 1, 2, 3, 4]),
    )
    f = pd.DataFrame(
        dict(
            M=[0.1, 0.12, 0.14, -0.01, 0.2, 0.09],
            E=[0.08, 0.10, 0.04, 0.1, 0.01, np.nan],
            D=[0.79, 0.98, 0.01, 0.5, 0.5, np.nan],
            prior=[0.1, 0.1, 0.1, 0.09, -0.01, np.nan],
            event_id=[0, 1, 2, 3, 4, -1],
        )
    )
    x = rank_lists(p, f, 0)
    assert x == {"M": [4, 2, 1, 5], "E": [1, 2, 4], "D": [1, 2]}


def test_archive_damage_is_rejected():
    x = b'{"cik":777}'
    assert unpack((1, "test", zlib.crc32(x), 0, len(x), x)) == {"cik": 777}
    with pytest.raises(AssertionError):
        unpack((1, "test", 0, 0, len(x), x))


def test_output_reconciliation():
    a = validate()
    assert len(a) == 213 and a.bps.gt(0).sum() == 192
