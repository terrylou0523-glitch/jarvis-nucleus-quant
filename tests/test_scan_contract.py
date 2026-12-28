"""Offline checks for report freshness and comparable scoring denominators."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from app.market_policy import GROUPS, MIN_COVERAGE, coverage
from app.scan_clock import plan, parse, receipt


class ScanReportTests(unittest.TestCase):
    def test_scored_funds_do_not_hide_missing_company_data(self):
        tag = GROUPS[0]
        decisions = {str(i): {"deep_status": "SCORED", "model": "NPORT"} for i in range(9)}
        decisions["company"] = {"deep_status": "DATA_PENDING"}
        data = {
            "decisions": decisions,
            "discovered_candidates": [{"ticker": k, "tag": tag} for k in decisions],
        }
        result = coverage(data)
        self.assertEqual(result[tag]["fraction"], MIN_COVERAGE)
        self.assertEqual(result[tag]["company_fraction"], 0)
        self.assertIsNone(result[GROUPS[1]]["fraction"])
        decisions["company"]["deep_status"] = "SCORED"
        self.assertEqual(coverage(data)[tag]["company_fraction"], 1)

    def test_partial_scan_keeps_last_good_time_and_never_claims_coverage(self):
        previous = {"last_ready_at": "2026-12-22T08:03:00Z"}
        meta = {
            "scanner_status": {"latest_run": {
                "started_at": "2026-12-23T09:04:00Z",
                "completed_at": "2026-12-23T09:12:00Z",
                "universe_scope": "US_FULL_MARKET",
            }},
            "as_of_date": "2026-12-22",
            "full_market_audit": {
                "quote_reference_session": "2026-12-22",
                "session_confirmed": True, "ranking_ready": False,
            },
        }
        report = receipt(meta, "schedule", {"scan": previous}, 1, "2026-12-22")
        self.assertFalse(report["ready"])
        self.assertEqual(report["last_ready_at"], previous["last_ready_at"])
        self.assertTrue(plan(parse("2026-12-23T09:35:00Z"), "schedule", {"scan": report})["run"])
        meta["full_market_audit"]["ranking_ready"] = True
        stale = receipt(meta, "schedule", {}, 1, "2026-12-23")
        self.assertFalse(stale["ready"])
        good = receipt(meta, "schedule", {}, 1, "2026-12-22")
        self.assertTrue(good["ready"])
        self.assertFalse(plan(parse("2026-12-23T09:35:00Z"), "schedule", {"scan": good})["run"])


if __name__ == "__main__":
    unittest.main()
