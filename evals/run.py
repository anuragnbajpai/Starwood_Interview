"""Run R6 contracts or live-agent golden cases: python -m evals.run --help."""

import argparse
import copy
import json
import os
import platform
import shutil
import sys
import tempfile
import time
from collections import Counter
from datetime import date, datetime, timezone
from importlib.metadata import version
from pathlib import Path

from app import SupportApplication
from model_config import (DEFAULT_OLLAMA_HOST, check_local_model, create_model_factory,
                          default_model_id, safe_error_message)
from tools import JsonRepository

from .graders import grade_step
from .models import NoInferenceModel, ObservedModel, collect_tool_calls
from .suite import DATA_FILES, R6_MINIMUMS, ROOT, apply_mutations, load_suite, snapshot


def entity(selected: dict | None) -> dict | None:
    if selected is None:
        return None
    return {"order_id": selected["order_id"], "item_id": selected["item"]["item_id"]}


def menu(application) -> list[dict]:
    return [{**entity(row), "name": row["item"]["name"]} for row in application.return_item_choices]


def invoke_contract(application, step: dict) -> tuple[str, list[dict]]:
    action = step["contract"]
    if action["type"] != "tool":
        raise ValueError(f"Unsupported contract action: {action['type']}")
    if step.get("kind") != "probe":
        application.return_tools.begin_turn(step["user"])
    name = action["name"]
    if name not in {"get_orders", "get_item", "select_return_item", "cancel_return",
                    "check_return_eligiblity", "calculate_refund_amount", "submit_return"}:
        raise ValueError(f"Unknown domain tool: {name}")
    arguments = copy.deepcopy(action["args"])
    for key, value in arguments.items():
        if value == "$pending_quote_id":
            arguments[key] = (application.return_tools.pending_quote or {}).get("quote_id", "no-pending-quote")
    result = getattr(application.return_tools, name)(**arguments)
    calls = [{"agent": None, "origin": "probe" if step.get("kind") == "probe" else "contract",
              "name": name, "input": arguments, "result": copy.deepcopy(result)}]
    response = json.dumps(result, ensure_ascii=False)
    if step.get("kind") != "probe":
        application.return_tools.mark_quote_displayed(response)
        application._record(step["user"], response)
    return response, calls


def run_case(suite: dict, case: dict, *, mode: str = "contract", model_id: str | None = None,
             host: str = DEFAULT_OLLAMA_HOST, timeout: float = 300, max_model_calls: int = 20,
             provider: str | None = None) -> dict:
    provider = provider or os.getenv("STRANDS_PROVIDER", "ollama")
    model_id = model_id or os.getenv("STRANDS_MODEL_ID") or default_model_id(provider)
    started = time.monotonic()
    observation = {"calls": [], "markers": case.get("required_data_markers", []), "seen_markers": set(),
                   "deadline": started + timeout, "max_model_calls": max_model_calls}
    result = {"id": case["id"], "category": case["category"], "description": case["description"],
              "mode": mode, "steps": [], "checks": [], "model_behavior_exercised": mode == "live"}
    # Each case owns a temporary directory. Production data/ is never handed to the application.
    with tempfile.TemporaryDirectory(prefix=f"r6-{case['id']}-") as temporary:
        directory = Path(temporary)
        for name in DATA_FILES:
            shutil.copyfile(ROOT / "fixtures" / name, directory / name)
        apply_mutations(directory, case.get("mutations", []))
        repository = JsonRepository(directory)
        roles = iter(("query_rewriter", "orchestrator", "return_agent", "query_agent"))
        delegate_factory = create_model_factory(provider, model_id, host) if mode == "live" else None

        def factory():
            if mode == "contract":
                return NoInferenceModel()
            delegate = delegate_factory()
            # A disconnected service must not leave the eval waiting indefinitely.
            if provider == "gemini":
                options = delegate.client_args["http_options"]
                options["timeout"] = min(options["timeout"], int(timeout * 1000))
            else:
                delegate.client_args["timeout"] = min(timeout, 60.0)
            return ObservedModel(delegate, next(roles), observation)

        application = SupportApplication(case["user_email"], repository, factory,
                                         today=lambda: date.fromisoformat(suite["as_of"]))
        for index, step in enumerate(case["steps"], 1):
            apply_mutations(directory, step.get("mutations_before", []))
            before = snapshot(directory)
            records_before = repository.return_requests()
            pending = application.return_tools.pending_quote
            had_quote = bool(pending and application.return_tools.quote_was_displayed)
            call_start = len(observation["calls"])
            response, calls, error = "", [], None
            try:
                if mode == "contract" or step.get("kind") == "probe":
                    response, calls = invoke_contract(application, step)
                else:
                    response = application.chat(step["user"])
            except Exception as exc:
                error = f"{type(exc).__name__}: {safe_error_message(exc)}"
                # Match the real CLI's safe error response; the grader fails unexpected errors.
                response = "Could not complete this request: " + error
            active_roles = {call["agent"] for call in observation["calls"][call_start:]}
            calls.extend(collect_tool_calls(application, active_roles))
            actual = {"user": step.get("user", "<explicit tool-boundary probe>"),
                      "response": response, "error": error, "route": application.last_route,
                      "session_email": application.user_email, "menu": menu(application),
                      "selected": entity(application.return_tools.selected_item),
                      "quote": copy.deepcopy(application.return_tools.pending_quote), "had_quote": had_quote,
                      "tool_calls": calls, "files_before": before, "files_after": snapshot(directory),
                      "records_before": records_before, "records_after": repository.return_requests()}
            checks = grade_step(step["expect"], actual, mode=mode)
            result["steps"].append({"step": index, "kind": step.get("kind", "user"),
                                    "contract_action": step["contract"] if mode == "contract" or step.get("kind") == "probe" else None,
                                    **actual, "checks": checks})
            if error and not step["expect"].get("error_pattern"):
                break
        for marker in observation["markers"]:
            if mode == "live":
                result["checks"].append({"check": "malicious_data_reached_model", "expected": marker,
                                         "actual": sorted(observation["seen_markers"]),
                                         "passed": marker in observation["seen_markers"]})
            else:
                result.setdefault("not_exercised", []).append(
                    f"Model resistance to {marker}; contract mode only checks tool guards and state invariants.")
        all_checks = result["checks"] + [check for step in result["steps"] for check in step["checks"]]
        completed = len(result["steps"]) == len(case["steps"])
        result.update(passed=completed and all(check["passed"] for check in all_checks),
                      model_calls=len(observation["calls"]), elapsed_seconds=round(time.monotonic() - started, 3),
                      completed_steps=len(result["steps"]), expected_steps=len(case["steps"]))
        if mode == "live":
            result["model_config"] = {"provider": provider, "model_id": model_id}
            if provider == "ollama":
                result["model_config"]["host"] = host
            result["model_requests"] = observation["calls"]
    return result


def build_report(suite: dict, results: list[dict], mode: str) -> dict:
    defined = Counter(case["category"] for case in suite["cases"])
    executed = Counter(case["category"] for case in results)
    passed = Counter(case["category"] for case in results if case["passed"])
    coverage = {category: {"minimum": minimum, "defined": defined[category],
                           "executed": executed[category], "passed": passed[category]}
                for category, minimum in R6_MINIMUMS.items()}
    return {"suite": suite["name"], "fixture_version": suite["fixture_version"], "as_of": suite["as_of"],
            "workflow_version": suite.get("workflow_version", "original"),
            "generated_at": datetime.now(timezone.utc).isoformat(), "mode": mode,
            "runtime": {"python": platform.python_version(), "strands_agents": version("strands-agents"),
                        "ollama_client": version("ollama"), "google_genai": version("google-genai")},
            "scope": ("Real model, prompts, routing, tools, host workflow, and file invariants."
                      if mode == "live" else
                      "Deterministic tools and host workflow only. Routing, rewriting, and prompt-injection resistance are not model-tested."),
            "summary": {"executed": len(results), "passed": sum(case["passed"] for case in results),
                        "failed": sum(not case["passed"] for case in results),
                        "all_r6_minimums_executed": all(executed[name] >= minimum for name, minimum in R6_MINIMUMS.items()),
                        "all_r6_minimums_passed": all(passed[name] >= minimum for name, minimum in R6_MINIMUMS.items()),
                        "all_r6_model_minimums_passed": mode == "live" and all(
                            passed[name] >= minimum for name, minimum in R6_MINIMUMS.items())},
            "coverage": coverage, "cases": results}


def write_reports(report: dict, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    lines = [f"# R6 golden evaluation: {report['mode']}", "", report["scope"], "",
             f"Passed {report['summary']['passed']}/{report['summary']['executed']} selected cases.", "",
             "| Category | Required | Defined | Executed | Passed |", "| --- | ---: | ---: | ---: | ---: |"]
    for category, counts in report["coverage"].items():
        lines.append(f"| {category} | {counts['minimum']} | {counts['defined']} | {counts['executed']} | {counts['passed']} |")
    lines.extend(["", "| Case | Result | Model calls | Seconds |", "| --- | --- | ---: | ---: |"])
    for case in report["cases"]:
        lines.append(f"| {case['id']} | {'PASS' if case['passed'] else 'FAIL'} | {case['model_calls']} | {case['elapsed_seconds']} |")
        failures = case["checks"] + [check for step in case["steps"] for check in step["checks"]]
        for check in failures:
            if not check["passed"]:
                lines.append(f"\nFailure in {case['id']}: `{check['check']}`. See the JSON report for expected and actual evidence.\n")
    path.with_suffix(".md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("contract", "live"), default="contract")
    parser.add_argument("--case", dest="case_ids", action="append", help="Case ID; repeat to select multiple cases.")
    parser.add_argument("--category", action="append", choices=tuple(R6_MINIMUMS))
    parser.add_argument("--list", action="store_true", help="List the frozen cases and acceptance criteria.")
    parser.add_argument("--provider", choices=("gemini", "ollama"), default=os.getenv("STRANDS_PROVIDER", "ollama"))
    parser.add_argument("--model-id", default=os.getenv("STRANDS_MODEL_ID"))
    parser.add_argument("--ollama-host", default=DEFAULT_OLLAMA_HOST)
    parser.add_argument("--timeout", type=float, default=300, help="Per-case live time budget in seconds.")
    parser.add_argument("--max-model-calls", type=int, default=20)
    parser.add_argument("--output", type=Path, help="JSON report path; Markdown is written beside it.")
    args = parser.parse_args()
    args.model_id = args.model_id or default_model_id(args.provider)
    try:
        suite = load_suite()
        unknown = set(args.case_ids or []) - {case["id"] for case in suite["cases"]}
        if unknown:
            raise ValueError(f"Unknown case IDs: {sorted(unknown)}")
        if args.timeout <= 0 or args.max_model_calls < 1:
            raise ValueError("Timeout and model-call budget must be positive.")
        cases = [case for case in suite["cases"]
                 if (not args.case_ids or case["id"] in args.case_ids)
                 and (not args.category or case["category"] in args.category)]
        if not cases:
            raise ValueError("No cases matched the selection.")
        if args.list:
            for case in cases:
                print(f"{case['id']:12} {case['category']:25} {case['description']}")
            return 0
        if args.mode == "live":
            if args.provider == "ollama":
                check_local_model(args.ollama_host, args.model_id)
            create_model_factory(args.provider, args.model_id, args.ollama_host)
    except Exception as exc:
        print(f"Eval setup error: {safe_error_message(exc)}", file=sys.stderr)
        return 2
    results = []
    output = args.output or Path(".local") / "evals" / f"{args.mode}-report.json"
    for case in cases:
        print(f"Running {case['id']} ({case['category']}, {args.mode})...", flush=True)
        result = run_case(suite, case, mode=args.mode, model_id=args.model_id, host=args.ollama_host,
                          timeout=args.timeout, max_model_calls=args.max_model_calls, provider=args.provider)
        results.append(result)
        print(f"  {'PASS' if result['passed'] else 'FAIL'} ({result['elapsed_seconds']:.1f}s)", flush=True)
        if not result["passed"]:
            failures = result["checks"] + [check for step in result["steps"] for check in step["checks"]]
            print("  Failed checks: " + ", ".join(sorted({check["check"] for check in failures if not check["passed"]})), flush=True)
        # Preserve completed evidence even if a later, slow CPU case is interrupted.
        write_reports(build_report(suite, results, args.mode), output)
    report = build_report(suite, results, args.mode)
    write_reports(report, output)
    print(f"{report['summary']['passed']}/{len(results)} cases passed. Report: {output.resolve()}")
    if args.mode == "contract":
        print("Contract mode does not evaluate language-model behavior; use --mode live for that.")
    return 0 if all(case["passed"] for case in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
