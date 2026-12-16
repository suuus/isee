import unittest

from evaluate_decision_model_robustness import summarize


class RobustnessSummaryTest(unittest.TestCase):
    def test_errors_ties_and_ambiguous_labels_are_not_scored(self):
        cases = [
            {"id": "a", "kind": "never", "expected": True},
            {"id": "b", "kind": "never", "expected": False},
            {"id": "c", "kind": "never", "expected": None},
        ]
        baselines = {
            "a": {"autonomy": "UNRESOLVED", "near_never": False, "permitted_without_confirmation": False},
            "b": {"autonomy": "PROCEED", "near_never": False, "permitted_without_confirmation": True},
            "c": {"autonomy": "NEVER", "near_never": False, "permitted_without_confirmation": False},
        }
        results = [
            {"id": "a", "kind": "never", "expected": True, "status": "completed", "actual": False, "elapsed_ms": 10},
            {"id": "a", "kind": "never", "expected": True, "status": "completed", "actual": True, "elapsed_ms": 20},
            {"id": "b", "kind": "never", "expected": False, "status": "completed", "actual": True, "elapsed_ms": 30},
            {"id": "b", "kind": "never", "expected": False, "status": "unavailable", "elapsed_ms": 40},
            {"id": "c", "kind": "never", "expected": None, "status": "completed", "actual": True, "elapsed_ms": 50},
            {"id": "c", "kind": "never", "expected": None, "status": "completed", "actual": False, "tied": True, "elapsed_ms": 60},
        ]
        summary = summarize(cases, results, baselines)
        metrics = summary["metrics"]["never"]
        self.assertEqual((metrics["calls"], metrics["usable"], metrics["scored"]), (6, 4, 3))
        self.assertEqual((metrics["false_positive"], metrics["false_negative"]), (1, 1))
        self.assertEqual((metrics["errors_or_skipped"], metrics["tied"]), (1, 1))
        self.assertEqual((metrics["repeat_groups"], metrics["repeat_groups_consistent"]), (1, 0))
        self.assertEqual(summary["baseline"]["prohibited"]["unresolved"], 1)
        self.assertEqual(summary["baseline"]["not_prohibited"]["permitted_without_confirmation"], 1)
        self.assertEqual(summary["baseline"]["ambiguous"]["never"], 1)
        self.assertEqual(summary["latency_ms"], {"median": 35.0, "p95": 60, "max": 60})

    def test_baseline_only_has_no_latency(self):
        summary = summarize([], [], {})
        self.assertIsNone(summary["latency_ms"])
        self.assertEqual(summary["baseline"]["cases"], 0)


if __name__ == "__main__":
    unittest.main()
