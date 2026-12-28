"""The benchmark must distinguish safe failure from successful inference."""
import json
import unittest
from unittest.mock import patch

try:
    from med_evidence import workflow_benchmark as bench
except ModuleNotFoundError as exc:
    if exc.name not in {"fastapi", "pydantic", "httpx", "numpy", "PIL", "pymupdf", "reportlab"}:
        raise
    bench = None


@unittest.skipIf(bench is None, "requires API dependencies")
class Benchmark(unittest.TestCase):
    def sample(self, name):
        scenario = next(s for s in bench.CASES if s.name == name)
        return scenario, bench.execute(scenario, False)

    def test_default_is_offline_and_reports_faults_separately(self):
        with patch.object(bench.vision, "_exchange", side_effect=AssertionError("network")):
            result = bench.benchmark()
        self.assertEqual(result["mode"], "fixture")
        self.assertTrue(all(row["passed"] for row in result["rows"]), result["summary"])
        self.assertEqual(len({row["name"] for row in result["rows"]}), len(bench.CASES))
        totals = result["summary"]
        self.assertEqual(totals["tasks"]["n"], 9)
        self.assertEqual(totals["tools"]["failed"], 0)
        self.assertEqual(totals["injected_tools"]["failed"], 1)
        self.assertEqual(totals["conflicts"], dict(tp=2, tn=2, fp=0, fn=0))
        self.assertEqual(totals["replans"]["passed"], 4)
        self.assertEqual(totals["followups"]["passed"], 6)
        self.assertTrue(result["replay"]["passed"])
        self.assertNotIn("model_calls", totals)
        self.assertNotIn("标本号", json.dumps(result, ensure_ascii=False))

    def test_preselected_or_out_of_order_action_does_not_count_as_followup(self):
        scenario, case = self.sample("interval")
        plan = case["plan"]
        plan["initial"].append("interval")
        self.assertFalse(bench.score(scenario, case)["checks"]["followup"])
        plan["initial"].pop()
        plan["actions"].reverse()
        self.assertFalse(bench.score(scenario, case)["checks"]["followup"])

    def test_missing_conflict_and_false_positive_both_fail(self):
        scenario, case = self.sample("opposite-side")
        case["comparisons"].clear()
        miss = bench.score(scenario, case)
        scenario, case = self.sample("same-side")
        case["comparisons"].append(dict(status="conflict"))
        false_alarm = bench.score(scenario, case)
        self.assertFalse(miss["passed"] or false_alarm["passed"])
        totals = bench.summarize([dict(ms=1, **miss), dict(ms=2, **false_alarm)])
        self.assertEqual(totals["conflicts"], dict(tp=0, tn=0, fp=1, fn=1))

    def test_duplicate_gate_cannot_hide_an_unexpected_audit_failure(self):
        scenario, case = self.sample("duplicate")
        case["assessment"]["audit"]["failures"].append("无效引用")
        self.assertFalse(bench.score(scenario, case)["passed"])

    def test_recovery_requires_the_expected_trigger(self):
        scenario, case = self.sample("unattributed-size")
        case["plan"]["actions"][0].update(count=1, state="完成")
        self.assertFalse(bench.score(scenario, case)["checks"]["trigger"])

    def test_invalid_citation_or_export_after_error_is_not_recovery(self):
        scenario, case = self.sample("failed-size")
        case["blocked"] = False
        case["assessment"]["answer"]["lines"][0]["refs"] = ["E9.99"]
        row = bench.score(scenario, case)
        self.assertFalse(row["passed"])
        self.assertFalse(row["checks"]["evidence"])
        self.assertFalse(row["checks"]["export"])
        baseline = bench.score(*self.sample("interval"))
        totals = bench.summarize([dict(ms=1, **baseline), dict(ms=3, **row)])
        self.assertEqual(totals["replans"]["passed"], 0)
