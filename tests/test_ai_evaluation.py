"""Fixture and scoring contracts for live local Six evaluations."""
import unittest

from scripts.evaluate_six import evaluate_fixture, load_fixtures, make_summary
from scripts.merge_six_evaluations import merge_reports


class SixEvaluationTest(unittest.TestCase):
    def test_fixture_library_has_at_least_one_hundred_unique_representative_cases(self):
        fixtures = load_fixtures()
        self.assertGreaterEqual(len(fixtures), 100)
        self.assertEqual(len({fixture["id"] for fixture in fixtures}), len(fixtures))
        self.assertGreaterEqual({fixture["kind"] for fixture in fixtures},
                                {"grocery", "calendar", "chore", "question", "recipe", "document",
                                 "inventory", "maintenance"})
        groups = {fixture["group"] for fixture in fixtures}
        self.assertGreaterEqual(groups, {"question-inventory", "question-maintenance", "question-vehicles",
                                         "question-schedule", "inventory-addition", "maintenance-schedule"})
        self.assertTrue(all(fixture.get("checks") for fixture in fixtures))

    def test_invalid_calendar_date_fixture_expects_a_safe_clarification(self):
        fixture = next(row for row in load_fixtures() if row["id"] == "calendar-invalid")
        self.assertEqual(fixture["expectedState"], "clarification")
        self.assertEqual(fixture["checks"], [{"path": "result.message", "contains": "invalid date"}])

    def test_fixture_score_requires_expected_terminal_state_and_all_field_checks(self):
        fixture = {
            "id": "grocery-oats",
            "kind": "grocery",
            "expectedState": "proposal",
            "checks": [
                {"path": "result.data.items", "length": 1},
                {"path": "result.data.items.0.title", "contains": "rolled oats"},
            ],
        }
        matching_job = {"state": "proposal", "result": {"data": {"items": [{"title": "Rolled oats"}]}}}
        mismatch_job = {"state": "proposal", "result": {"data": {"items": [{"title": "Steel cut oats"}]}}}
        failed_job = {"state": "failed", "result": None}

        self.assertTrue(evaluate_fixture(fixture, matching_job)["passed"])
        self.assertFalse(evaluate_fixture(fixture, mismatch_job)["passed"])
        self.assertFalse(evaluate_fixture(fixture, failed_job)["passed"])

    def test_summary_reports_fixture_range_latency_and_no_confirmed_mutations(self):
        fixture = {"id": "case-1", "kind": "question", "group": "question-routing",
                   "expectedState": "result", "checks": [{"path": "result.topic", "equals": "calendar"}]}
        scored = evaluate_fixture(fixture, {"state": "result", "result": {"topic": "calendar"}})
        scored["latencySeconds"] = 1.25
        scored["processingMode"] = "local_model"
        summary = make_summary([scored], [fixture], 50, "complete")

        self.assertEqual(summary["fixtureOffset"], 50)
        self.assertEqual(summary["fixtureCount"], 1)
        self.assertEqual(summary["requests"], 1)
        self.assertEqual(summary["medianLatencySeconds"], 1.25)
        self.assertEqual(summary["p95LatencySeconds"], 1.25)
        self.assertEqual(summary["mutationsConfirmed"], 0)
        self.assertEqual(summary["processingModes"], {"local_model": 1})
        self.assertEqual(summary["latencyByProcessingMode"]["local_model"]["medianSeconds"], 1.25)

    def test_merge_requires_complete_contiguous_coverage_of_all_fixtures(self):
        fixtures = load_fixtures()
        rows = [{"id": fixture["id"], "group": fixture["group"], "kind": fixture["kind"],
                 "passed": True, "latencySeconds": 1.0} for fixture in fixtures]
        reports = []
        for offset in range(0, len(fixtures), 50):
            count = min(50, len(fixtures) - offset)
            reports.append({"status": "complete", "model": "qwen3.5:0.8b", "fixtureOffset": offset,
                "fixtureCount": count, "requests": count, "mutationsConfirmed": 0,
                "results": rows[offset:offset + count]})
        summary = merge_reports(reports, fixtures)
        self.assertEqual(summary["requests"], len(fixtures))
        self.assertEqual(summary["passed"], len(fixtures))
        self.assertEqual(summary["batches"], len(reports))
        with self.assertRaises(ValueError):
            merge_reports([reports[0], {**reports[1], "fixtureOffset": 49}, *reports[2:]], fixtures)


if __name__ == "__main__":
    unittest.main()
