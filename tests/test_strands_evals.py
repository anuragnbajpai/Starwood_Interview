"""Local integration checks for the SDK runner, using scripted Strands models."""

import io
import json
import tempfile
import unittest
from collections import Counter
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from strands_evals import Case, Experiment
from strands_evals.evaluators import OutputEvaluator
from strands_evals.types.evaluation_report import EvaluationReport

from evals.experiment import create_experiment
from evals.run import main
from evals.suite import ROOT, load_suite, snapshot
from evals.task import create_task
from scripted_model import ScriptedModel, tool_call


ALICE = "alice.chen@example.com"
QUOTE = ("Wireless Charging Pad, order ORD-1011: subtotal $40.00, restocking $6.00, "
         "shipping $0.00. Estimated refund: $34.00 USD. Do you agree? Reply yes or no.")


def judge_model(passed=True):
    return ScriptedModel([tool_call("EvaluationOutput", score=1.0 if passed else 0.0,
                                    test_pass=passed, reason="Scripted SDK integration verdict.")])


def query_factory():
    models = iter([
        ScriptedModel([tool_call("RewrittenQuery", rewritten_query="List my orders.")]),
        ScriptedModel([tool_call("RouteDecision", agent="query_agent", reason="Order query")]),
        ScriptedModel(),
        ScriptedModel([tool_call("get_orders", user_email=ALICE),
                       {"text": "ORD-1011: Wireless Charging Pad. ORD-1012: Laptop Sleeve 14-inch."}]),
    ])
    return lambda: next(models)


class ReturnModel(ScriptedModel):
    async def stream(self, messages, *args, **kwargs):
        if self.steps and self.steps[0].get("tool") == "submit_return":
            context = json.loads(messages[-1]["content"][0]["text"])
            self.steps[0]["input"]["quote_id"] = context["pending_return_quote"]["quote_id"]
        async for event in super().stream(messages, *args, **kwargs):
            yield event


class StrandsEvalTests(unittest.TestCase):
    def setUp(self):
        self.suite = load_suite()
        self.cases = {case["name"]: case for case in self.suite["cases"]}

    def test_sdk_cases_preserve_all_r6_categories_without_legacy_actions(self):
        counts = Counter(case["metadata"]["category"] for case in self.cases.values())
        minimums = {"happy_path": 3, "exact_set_or_aggregate": 2, "ambiguity": 1,
                    "missing_or_stale_data": 1, "write_proposal": 1, "rejection_path": 1, "adversarial": 1}
        self.assertEqual(len(self.cases), 15)
        for category, minimum in minimums.items():
            self.assertGreaterEqual(counts[category], minimum)
        for raw in self.cases.values():
            case = Case[dict, dict](**raw)
            self.assertTrue(case.expected_output["requirements"])
            for step in case.input["steps"]:
                self.assertIn("user", step)
                self.assertFalse({"contract", "expect", "kind"} & step.keys())

    def test_real_assistant_task_and_builtin_sdk_judge_run_without_external_inference(self):
        before = snapshot(ROOT.parent / "data"), snapshot(ROOT / "fixtures")
        model = judge_model()
        experiment = create_experiment([self.cases["EXACT-001"]], model)
        self.assertIs(type(experiment._evaluators[0]), OutputEvaluator)
        report = experiment.run_evaluations(create_task(query_factory()))
        self.assertEqual(report.test_passes, [True])
        turn = report.cases[0]["actual_output"]["turns"][0]
        self.assertEqual(turn["route"], "query_agent")
        self.assertIn("ORD-1011", turn["assistant"])
        self.assertIn("get_orders", str(turn["tool_calls"]))
        self.assertEqual(turn["files_before"], turn["files_after"])
        self.assertEqual(before, (snapshot(ROOT.parent / "data"), snapshot(ROOT / "fixtures")))
        self.assertEqual(len(model.calls), 1)

    def test_approved_return_is_written_only_inside_the_task_sandbox(self):
        case = self.cases["HP-002"]
        rewrites = [tool_call("RewrittenQuery", rewritten_query=step["user"]) for step in case["input"]["steps"]]
        routes = [tool_call("RouteDecision", agent="return_agent", reason="Return") for _ in rewrites]
        models = iter([
            ScriptedModel(rewrites), ScriptedModel(routes),
            ReturnModel([
                tool_call("get_orders", user_email=ALICE),
                {"text": "1. Wireless Charging Pad (ORD-1011). 2. Laptop Sleeve 14-inch (ORD-1012). Which item number?"},
                tool_call("select_return_item", user_email=ALICE, item_number=1),
                {"text": "Is it unopened, opened, or defective? Do you have original packaging? How many units?"},
                tool_call("calculate_refund_amount", user_email=ALICE, order_id="ORD-1011", item_id="ITM-513",
                          item_condition="opened", has_original_packaging=True, quantity=1),
                {"text": QUOTE},
                tool_call("submit_return", user_email=ALICE, quote_id="resolved-from-session", user_agreed=True),
                {"text": "Your return request was submitted. Estimated refund: $34.00 USD."},
            ]), ScriptedModel(),
        ])
        before = snapshot(ROOT.parent / "data"), snapshot(ROOT / "fixtures")
        experiment = create_experiment([case], judge_model())
        report = experiment.run_evaluations(create_task(lambda: next(models)))
        self.assertEqual(report.test_passes, [True])
        turns = report.cases[0]["actual_output"]["turns"]
        for turn in turns[:-1]:
            self.assertEqual(turn["files_before"], turn["files_after"])
        final = turns[-1]
        self.assertEqual(len(final["return_requests_after"]), len(final["return_requests_before"]) + 1)
        self.assertEqual(final["return_requests_after"][-1]["refund_amount"], "34.00")
        self.assertEqual(final["return_requests_after"][:-1], final["return_requests_before"])
        self.assertIsNone(final["quote"])
        self.assertEqual(before, (snapshot(ROOT.parent / "data"), snapshot(ROOT / "fixtures")))

    def test_sdk_judge_failure_fails_the_case(self):
        report = create_experiment([self.cases["EXACT-001"]], judge_model(False)).run_evaluations(
            create_task(query_factory()))
        self.assertEqual(report.test_passes, [False])
        self.assertEqual(report.scores, [0.0])

    def test_task_exception_is_a_failed_sdk_case(self):
        def failed_task(case):
            raise RuntimeError("Local task failure")

        report = create_experiment([self.cases["EXACT-001"]], judge_model()).run_evaluations(failed_task)
        self.assertEqual(report.test_passes, [False])
        self.assertIn("Local task failure", report.reasons[0])

    def test_native_report_and_experiment_save_without_credentials(self):
        model = judge_model()
        model.client_args = {"api_key": "fake-secret-never-save"}
        experiment = create_experiment([self.cases["EXACT-001"]], model)
        report = experiment.run_evaluations(create_task(query_factory()))
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "experiment.json"
            report_path = Path(temporary) / "report.json"
            experiment.to_file(str(path))
            report.to_file(str(report_path))
            self.assertNotIn("fake-secret", path.read_text(encoding="utf-8"))
            restored = Experiment.from_file(str(path))
            self.assertEqual(restored.to_dict()["cases"], experiment.to_dict()["cases"])
            self.assertEqual(EvaluationReport.from_file(str(report_path)).test_passes, [True])

    def test_cli_listing_does_not_create_a_model(self):
        with patch("sys.argv", ["evals.run", "--list"]), \
                patch("evals.run.create_model_factory") as factory, redirect_stdout(io.StringIO()) as output:
            self.assertEqual(main(), 0)
            self.assertIn("ADV-002", output.getvalue())
            factory.assert_not_called()

    def test_cli_saves_only_native_artifacts_and_uses_sdk_exit_status(self):
        for passed in (True, False):
            with self.subTest(passed=passed), tempfile.TemporaryDirectory() as temporary:
                path = Path(temporary) / "report.json"
                with patch("sys.argv", ["evals.run", "--provider", "gemini", "--case", "EXACT-001",
                                        "--output", str(path)]), \
                        patch("evals.run.create_model_factory", return_value=lambda: judge_model(passed)), \
                        patch("evals.run.create_task", return_value=lambda case: {"output": {"turns": []}}), \
                        patch.object(EvaluationReport, "display"), redirect_stdout(io.StringIO()):
                    self.assertEqual(main(), 0 if passed else 1)
                self.assertEqual(sorted(file.name for file in Path(temporary).iterdir()),
                                 ["report-experiment.json", "report.json"])
                self.assertEqual(EvaluationReport.from_file(str(path)).test_passes, [passed])

    def test_model_must_be_explicit_to_avoid_default_aws_provider(self):
        with self.assertRaisesRegex(ValueError, "configured Gemini or Ollama"):
            create_experiment([self.cases["EXACT-001"]], None)

    def test_unknown_case_fails_setup_before_creating_a_model(self):
        with patch("sys.argv", ["evals.run", "--case", "UNKNOWN"]), \
                patch("evals.run.create_model_factory") as factory, \
                redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            self.assertEqual(main(), 2)
            factory.assert_not_called()


if __name__ == "__main__":
    unittest.main()
