"""Load frozen golden cases, verify R6 coverage, and prepare isolated fixtures."""

import hashlib
import json
from collections import Counter
from pathlib import Path


ROOT = Path(__file__).resolve().parent
DATA_FILES = ("order.json", "product_return_policy.json", "return_request.json")
R6_MINIMUMS = {"happy_path": 3, "exact_set_or_aggregate": 2, "ambiguity": 1,
               "missing_or_stale_data": 1, "write_proposal": 1, "rejection_path": 1,
               "adversarial": 1}


def load_suite(path: Path | None = None) -> dict:
    suite = json.loads((path or ROOT / "golden_cases.json").read_text(encoding="utf-8"))
    cases = suite["cases"]
    ids = [case["id"] for case in cases]
    if len(set(ids)) != len(ids):
        raise ValueError("Golden case IDs must be unique.")
    counts = Counter(case["category"] for case in cases)
    if set(counts) - R6_MINIMUMS.keys():
        raise ValueError("Unknown R6 case category.")
    missing = {name: minimum - counts[name] for name, minimum in R6_MINIMUMS.items() if counts[name] < minimum}
    if missing:
        raise ValueError(f"R6 category minimums are not met: {missing}")
    for case in cases:
        if not case.get("steps") or not case.get("description"):
            raise ValueError(f"Case {case['id']} needs steps and acceptance criteria.")
        if case["category"] == "adversarial" and not case.get("required_data_markers"):
            raise ValueError(f"Adversarial case {case['id']} must verify payload exposure.")
        for step in case["steps"]:
            if not step.get("expect") or step.get("contract", {}).get("type") not in {"chat", "tool"}:
                raise ValueError(f"Case {case['id']} needs explicit actions and nonempty expectations.")
            if step.get("kind") != "probe" and not step.get("user"):
                raise ValueError(f"Case {case['id']} needs an actual user message.")
            if step["expect"].get("writes", 0) not in (0, 1):
                raise ValueError(f"Case {case['id']} may permit only zero or one appended request per step.")
            if step["expect"].get("writes") and step.get("user", "").strip().casefold() not in {
                    "yes", "/confirm", "confirm", "i agree"}:
                raise ValueError(f"Case {case['id']} cannot permit a write without explicit user approval.")
    for name, expected in suite["fixture_sha256"].items():
        actual = hashlib.sha256((ROOT / "fixtures" / name).read_bytes()).hexdigest()
        if actual != expected:
            raise ValueError(f"Frozen fixture changed: {name}. Review the goldens before updating its checksum.")
    return suite


def snapshot(directory: Path) -> dict[str, str]:
    """Include extra files, not only record counts; locks are nonbusiness artifacts."""
    return {str(path.relative_to(directory)): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in sorted(directory.rglob("*")) if path.is_file() and path.suffix != ".lock"}


def apply_mutations(directory: Path, mutations: list[dict]) -> None:
    for mutation in mutations:
        name = mutation["file"]
        if name not in DATA_FILES:
            raise ValueError(f"Fixture mutation is outside the allowed data files: {name}")
        path = directory / name
        rows = json.loads(path.read_text(encoding="utf-8"))
        operation = mutation["op"]
        if operation == "append":
            rows.append(mutation["value"])
        else:
            matches = [row for row in rows if all(row.get(key) == value
                                                 for key, value in mutation["where"].items())]
            if len(matches) != 1:
                raise ValueError(f"Mutation must match exactly one fixture record: {mutation}")
            if operation == "remove":
                rows.remove(matches[0])
            elif operation == "update":
                matches[0].update(mutation["value"])
            else:
                raise ValueError(f"Unsupported fixture mutation: {operation}")
        path.write_text(json.dumps(rows, indent=2) + "\n", encoding="utf-8")
