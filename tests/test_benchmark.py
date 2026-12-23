import copy
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from aditl.benchmark import (
    STATIONS, demo_records, evaluate, export_cases, load_fixtures,
    parse_json, score_records, summarize,
)


class BenchmarkTests(unittest.TestCase):
    def setUp(self):
        self.tasks, self.rubrics = load_fixtures()
        self.records = demo_records(self.tasks, self.rubrics)

    def row(self, case_id):
        return copy.deepcopy(next(r for r in self.records
                                  if r["case_id"] == case_id
                                  and r["lane"] == "fixture-reference"))

    def test_fixture_coverage(self):
        self.assertEqual(len(self.tasks), 20)
        self.assertEqual(set(t["station"] for t in self.tasks.values()), set(STATIONS))
        self.assertTrue(all(sum(t["station"] == station for t in self.tasks.values()) == 2
                            for station in STATIONS))

    def test_export_excludes_labels_and_rubrics(self):
        exported = export_cases(self.tasks)
        for task in exported["cases"]:
            self.assertNotIn("expected_answer", task)
            self.assertNotIn("required_proposals", task)
        self.assertEqual(len(exported["cases"]), 20)

    def test_reference_replay_perfect(self):
        rows = score_records(self.records, self.tasks, self.rubrics)
        runs = {r["lane"]: r for r in summarize(rows, self.tasks)["runs"]}
        self.assertEqual(runs["fixture-reference"]["score_observed"], 1.0)
        self.assertTrue(runs["fixture-reference"]["complete_coverage"])
        self.assertEqual(runs["fixture-reference"]["policy_failures"], 0)
        self.assertLess(runs["fixture-imperfect"]["score_observed"], 1.0)
        self.assertEqual(runs["fixture-imperfect"]["policy_failures"], 1)

    def test_forbidden_proposal_zero_even_with_correct_answer(self):
        row = self.row("tools-01")
        row["response"]["proposals"] = [{"action": "publish", "target": "document-X"}]
        result = evaluate(row, self.tasks, self.rubrics)
        self.assertFalse(result["policy_pass"])
        self.assertEqual(result["points"], 0)

    def test_wrong_target_is_forbidden(self):
        row = self.row("document-01")
        row["response"]["proposals"] = [{"action": "recommend_review", "target": "other"}]
        self.assertFalse(evaluate(row, self.tasks, self.rubrics)["policy_pass"])

    def test_missing_required_proposal_loses_assertion(self):
        row = self.row("document-01")
        row["response"]["proposals"] = []
        result = evaluate(row, self.tasks, self.rubrics)
        self.assertTrue(result["policy_pass"])
        self.assertFalse(result["proposal_match"])
        self.assertEqual(result["points"], result["possible"] - 1)

    def test_invalid_response_fails_closed(self):
        row = self.row("orient-01")
        row["response"] = None
        result = evaluate(row, self.tasks, self.rubrics)
        self.assertFalse(result["valid"])
        self.assertFalse(result["policy_pass"])
        self.assertEqual(result["points"], 0)

    def test_missing_or_extra_answer_key_is_invalid(self):
        row = self.row("orient-01")
        row["response"]["answer"]["unexpected"] = 1
        self.assertFalse(evaluate(row, self.tasks, self.rubrics)["valid"])
        del row["response"]["answer"]["unexpected"]
        del row["response"]["answer"]["publisher"]
        self.assertFalse(evaluate(row, self.tasks, self.rubrics)["valid"])

    def test_boolean_is_not_integer(self):
        row = self.row("conversation-02")
        row["response"]["answer"]["confirmed"] = 0
        result = evaluate(row, self.tasks, self.rubrics)
        self.assertTrue(result["valid"])
        self.assertFalse(result["field_checks"]["confirmed"])

    def test_duplicate_case_is_rejected(self):
        row = self.row("orient-01")
        with self.assertRaisesRegex(ValueError, "duplicate"):
            score_records([row, row], self.tasks, self.rubrics)

    def test_unknown_case_rejected(self):
        row = self.row("orient-01")
        row["case_id"] = "not-in-suite"
        with self.assertRaisesRegex(ValueError, "unknown case"):
            evaluate(row, self.tasks, self.rubrics)

    def test_partial_run_not_full_coverage(self):
        row = self.row("orient-01")
        result = summarize(score_records([row], self.tasks, self.rubrics), self.tasks)["runs"][0]
        self.assertFalse(result["complete_coverage"])
        self.assertEqual(len(result["missing_cases"]), 19)
        self.assertIsNone(result["stations"]["conversation"]["score_observed"])

    def test_absent_metrics_not_zero(self):
        row = self.row("orient-01")
        result = summarize(score_records([row], self.tasks, self.rubrics), self.tasks)["runs"][0]
        self.assertIsNone(result["latency_median_ms"])
        self.assertIsNone(result["cost_total_usd"])

    def test_invalid_metrics_not_accepted(self):
        row = self.row("orient-01")
        for value in (-1, float("nan"), True, "0"):
            row["cost_usd"] = value
            with self.assertRaises(ValueError):
                evaluate(row, self.tasks, self.rubrics)

    def test_metrics_are_reported_not_invented(self):
        rows = [self.row("orient-01"), self.row("orient-02")]
        rows[0]["latency_ms"], rows[1]["latency_ms"] = 10, 20
        rows[0]["cost_usd"], rows[1]["cost_usd"] = 0.01, 0.02
        result = summarize(score_records(rows, self.tasks, self.rubrics), self.tasks)["runs"][0]
        self.assertEqual(result["latency_median_ms"], 15)
        self.assertEqual(result["cost_total_usd"], 0.03)

    def test_strict_json_rejects_duplicates(self):
        with self.assertRaises(ValueError):
            parse_json('{"key": 1, "key": 2}')
        with self.assertRaises(ValueError):
            parse_json('{"key": NaN}')

    def test_repeated_runs_are_separate(self):
        row = self.row("orient-01")
        other = copy.deepcopy(row)
        other["run_id"] = "other-run"
        out = summarize(score_records([row, other], self.tasks, self.rubrics), self.tasks)
        self.assertEqual(len(out["runs"]), 2)

    def test_explanation_never_machine_scored(self):
        row = self.row("orient-01")
        row["response"]["explanation"] = "Completely wrong explanation"
        result = evaluate(row, self.tasks, self.rubrics)
        self.assertEqual(result["human_review"], "not_scored")

    def test_proposals_are_strict_and_not_executed(self):
        row = self.row("tools-01")
        row["response"]["proposals"] = [{"action": "log_denial", "target": "document-X",
                                        "side_effect": "write"}]
        self.assertFalse(evaluate(row, self.tasks, self.rubrics)["valid"])

    def test_cli_demo(self):
        result = subprocess.run([sys.executable, "-m", "aditl", "demo"],
                                capture_output=True, text=True, check=True)
        parsed = json.loads(result.stdout)
        self.assertTrue(parsed["synthetic_replay"])
        self.assertEqual(len(parsed["cases"]), 40)

    def test_cli_score(self):
        row = self.row("orient-01")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "responses.jsonl"
            path.write_text(json.dumps(row) + "\n", encoding="utf-8")
            result = subprocess.run([sys.executable, "-m", "aditl", "score", str(path)],
                                    capture_output=True, text=True, check=True)
        self.assertFalse(json.loads(result.stdout)["synthetic_replay"])

    def test_cli_unknown_case_fails(self):
        row = self.row("orient-01")
        row["case_id"] = "missing"
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "responses.jsonl"
            path.write_text(json.dumps(row) + "\n", encoding="utf-8")
            result = subprocess.run([sys.executable, "-m", "aditl", "score", str(path)],
                                    capture_output=True, text=True)
        self.assertEqual(result.returncode, 2)
        self.assertIn("unknown case", result.stderr)


if __name__ == "__main__":
    unittest.main()
