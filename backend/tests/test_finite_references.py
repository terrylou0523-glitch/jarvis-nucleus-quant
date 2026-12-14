"""Never publish non-finite cross-sectional values or reward missing inputs."""

import json
import math

import pytest

from app.db import get_connection, init_db
from app.providers.seed_provider import seed_database
from app.resonance_engine import run_scoring_pipeline
from app.value_core import _frozen_scores, score_universe_value


def test_invalid_observations_cannot_rank_or_pollute_frozen_factors():
    data = [1, None, math.nan, math.inf, -math.inf, 3, 4]
    ref = {}
    assert _frozen_scores(data, ref, "1", False) == [100, 0, 0, 0, 0, 50, 0]
    assert _frozen_scores([3, 99, math.nan], ref, "1", True) == [50, 100, 0]
    assert ref == {"1": [1, 3, 4]}
    ref["1"].extend([math.nan, None])
    assert _frozen_scores([3], ref, "1", True) == [50]
    json.dumps(ref, allow_nan=False)


@pytest.mark.parametrize(
    "item,flag",
    [
        ("market_cap", "MISSING_MARKET_CAP"),
        ("avg_daily_vol_30d_usd", "MISSING_DOLLAR_VOLUME"),
        ("close_price", "MISSING_CLOSE"),
    ],
)
@pytest.mark.parametrize("bad", [None, math.nan, math.inf, -math.inf])
def test_unpriced_or_unverified_input_remains_unscored(item, flag, bad):
    bar = {"close_price": 10.0, "avg_daily_vol_30d_usd": 3.0e8, "market_cap": 2.0e10}
    bar[item] = bad
    ref = {}
    result = score_universe_value(
        [
            {
                "security": {"ticker": "A", "gics_sector": "Industrials"},
                "market_bar": bar,
                "pit_ttm": {"filing_date": "2026-11-13"},
            }
        ],
        rank_reference=ref,
    )[0]
    assert result["gate_status"] == "DATA_PENDING" and flag in result["gate_flags"]
    assert result["action_signal"] == "HOLD_MONITOR" and result["iv_base"] is None
    assert not any(ref.values())
    json.dumps([result, ref], allow_nan=False)


def test_actual_sql_null_in_mixed_frame_can_freeze_and_reuse(tmp_path):
    db = tmp_path / "mixed.db"
    init_db(db)
    with get_connection(db) as conn:
        seed_database(conn)
        d = conn.execute("SELECT MAX(trade_date) FROM daily_market_data").fetchone()[0]
        conn.execute(
            "UPDATE daily_market_data SET market_cap=NULL WHERE trade_date=? AND ticker='NEE'",
            (d,),
        )
        conn.execute(
            "UPDATE daily_market_data SET avg_daily_vol_30d_usd=NULL WHERE trade_date=? AND ticker='JPM'",
            (d,),
        )
        conn.execute(
            "UPDATE daily_market_data SET beta_2y=NULL WHERE trade_date=? AND ticker='O'",
            (d,),
        )
        ref = {"groups": {}, "members": {}}
        run_scoring_pipeline(conn, as_of_date=d, reference=ref)
        assert len(ref["ranking_members"]) >= 3 and len(ref["factors"]) == 19
        assert any(ref["factors"].values())
        levels = json.dumps(ref, allow_nan=False, sort_keys=True)
        checks = [
            dict(v)
            for v in conn.execute(
                "SELECT ticker,gate_status,iv_base,action_signal FROM valuation_and_scores WHERE as_of_date=?",
                (d,),
            )
        ]
        for name in ("NEE", "JPM"):
            result = next(t for t in checks if t["ticker"] == name)
            assert result["iv_base"] is None and result["gate_status"] == "DATA_PENDING"
            assert result["action_signal"] == "HOLD_MONITOR"
        assert any(
            v["iv_base"] is not None and math.isfinite(v["iv_base"]) for v in checks
        )
        restored = json.loads(levels)
        run_scoring_pipeline(conn, as_of_date=d, reference=restored)
        assert json.dumps(restored, allow_nan=False, sort_keys=True) == levels
