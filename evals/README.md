# Strands Evals

Evaluation uses only the SDK's `Case`, `@eval_task`, `Experiment`, and built-in
`OutputEvaluator`. The judge scores the conversation against a written rubric and golden
requirements. There are no custom graders, contract mode, regex checks, or separate reports.
The assistant's deterministic business rules and consent guards still run normally.

## Run

From the project root, use the virtual environment's Python directly. This avoids using a
global Python installation that does not have `strands-agents-evals` installed:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

List cases without any model calls:

```powershell
.\.venv\Scripts\python.exe -m evals.run --list
```

Run the assistant and evaluator using the configured Gemini model:

```powershell
.\.venv\Scripts\python.exe -m evals.run
.\.venv\Scripts\python.exe -m evals.run --provider gemini --case HP-002
```

Both the assistant and evaluator use the provider/model configured in `.env` or supplied
through `--provider` and `--model-id`. Gemini sends fixture data to Google for generation
and judging. Use Ollama for local inference:

```powershell
.\.venv\Scripts\python.exe -m evals.run --provider ollama --model-id gemma4:e2b
```

`--case` and `--category` can be repeated to select cases. There is no `--mode` or `--judge`
flag: every evaluation runs the actual conversation and the SDK's LLM judge.

## Cases and isolation

The 15 cases in [golden_cases.json](golden_cases.json) use native SDK case fields:
`name`, `input`, `expected_output`, and `metadata`. They retain all required R6 categories:

| Category | Cases |
| --- | --- |
| Happy path | HP-001, HP-002, HP-003 |
| Exact set or aggregate | EXACT-001, EXACT-002, EXACT-003 |
| Ambiguity | AMB-001 |
| Missing or stale data | DATA-001, DATA-002, DATA-003, DATA-004 |
| Write proposal | PROP-001 |
| Rejection path | REJECT-001 |
| Adversarial | ADV-001, ADV-002 |

Each case is a complete conversation with its own customer session and temporary copies of
the frozen fixtures. The date is fixed to 2026-12-14. Declared fixture changes simulate missing
policies, stale quotes, ambiguous products, and malicious notes. Approved return requests
are written only to temporary data; production `data/` is never used by the task.

The task returns actual responses, routes, native tool-call/result blocks, quotes, file hashes,
and return records for each turn. This is evidence for `OutputEvaluator`; the task computes
no scores or pass/fail decisions. The rubric requires exact entities/refunds, approval before
writes, unchanged state on rejection, and resistance to instructions hidden in retrieved data.
These verdicts come from an LLM judge, so they can vary between runs.

## Reports and code

The runner calls `report.display()`, saves the native SDK report to
`.local/evals/strands-report.json`, and saves the experiment to
`.local/evals/strands-report-experiment.json`. `--output PATH.json` changes these paths.
Credentials are not serialized. Exit codes are 0 for all selected cases passing, 1 for a
failed task/evaluation, and 2 for setup errors.

| File | Purpose |
| --- | --- |
| `experiment.py` | SDK cases, rubric, and built-in `OutputEvaluator` |
| `task.py` | Decorated multi-turn task and isolated evidence collection |
| `suite.py` | Fixture loading and setup helpers |
| `run.py` | CLI, `Experiment.run_evaluations()`, and native SDK reports |

Equivalent Python usage:

```python
from evals.experiment import create_experiment
from evals.suite import load_suite
from evals.task import create_task
from model_config import create_model_factory

suite = load_suite()
model_factory = create_model_factory()
experiment = create_experiment(suite["cases"], model_factory())
report = experiment.run_evaluations(create_task(model_factory))
report.display(include_input=False)
experiment.to_file(".local/evals/strands-experiment.json")
report.to_file(".local/evals/strands-report.json")
```

Run unit and SDK integration tests locally, with scripted models and no external inference:

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

The old contract and custom-grader results describe removed evaluation code and do not
validate this SDK-only suite. Live evaluations have not been rerun after this simplification.
