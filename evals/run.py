"""Run Strands Evals: python -m evals.run --help."""

import argparse
import os
import sys
from pathlib import Path

from model_config import (DEFAULT_OLLAMA_HOST, check_local_model, create_model_factory,
                          default_model_id, safe_error_message)

from .suite import load_suite

try:
    from .experiment import create_experiment
    from .task import create_task
except ModuleNotFoundError as exc:
    if exc.name != "strands_evals":
        raise
    print(
        "strands-agents-evals is missing from this Python environment.\n"
        "Use the project virtual environment:\n"
        "  .\\.venv\\Scripts\\python.exe -m evals.run\n"
        "Or install dependencies into your selected Python:\n"
        "  python -m pip install -r requirements.txt",
        file=sys.stderr,
    )
    raise SystemExit(2) from None


def main() -> int:
    # Rich's SDK report contains emoji unsupported by legacy Windows console encodings.
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", dest="case_ids", action="append", help="Case ID; repeat to select several.")
    parser.add_argument("--category", action="append", help="R6 category; repeat to select several.")
    parser.add_argument("--list", action="store_true", help="List cases without calling a model.")
    parser.add_argument("--provider", choices=("gemini", "ollama"), default=os.getenv("STRANDS_PROVIDER", "ollama"))
    parser.add_argument("--model-id", default=os.getenv("STRANDS_MODEL_ID"))
    parser.add_argument("--ollama-host", default=DEFAULT_OLLAMA_HOST)
    parser.add_argument("--output", type=Path, default=Path(".local/evals/strands-report.json"))
    args = parser.parse_args()
    try:
        suite = load_suite()
        unknown = set(args.case_ids or []) - {case["name"] for case in suite["cases"]}
        if unknown:
            raise ValueError(f"Unknown case IDs: {sorted(unknown)}")
        cases = [case for case in suite["cases"]
                 if (not args.case_ids or case["name"] in args.case_ids)
                 and (not args.category or case["metadata"]["category"] in args.category)]
        if not cases:
            raise ValueError("No cases matched the selection.")
        if args.list:
            for case in cases:
                print(f"{case['name']:12} {case['metadata']['category']:25} {case['metadata']['description']}")
            return 0
        if args.output.suffix != ".json":
            raise ValueError("--output must be a .json file.")
        model_id = args.model_id or default_model_id(args.provider)
        if args.provider == "ollama":
            check_local_model(args.ollama_host, model_id)
        model_factory = create_model_factory(args.provider, model_id, args.ollama_host)
        experiment = create_experiment(cases, model_factory())
        experiment_path = args.output.with_name(f"{args.output.stem}-experiment.json")
        experiment.to_file(str(experiment_path))
    except Exception as exc:
        print(f"Eval setup error: {safe_error_message(exc)}", file=sys.stderr)
        return 2

    task = create_task(model_factory)

    def run_conversation(case):
        print(f"Running {case.name} ({case.metadata['category']})...", flush=True)
        return task(case)

    report = experiment.run_evaluations(run_conversation)
    report.to_file(str(args.output))
    report.display(include_input=False, include_meta=False)
    passed = sum(report.test_passes)
    print(f"{passed}/{len(cases)} cases passed. Report: {args.output.resolve()}")
    return 0 if len(report.test_passes) == len(cases) and all(report.test_passes) else 1


if __name__ == "__main__":
    raise SystemExit(main())
