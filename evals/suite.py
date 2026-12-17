"""Load SDK case data and prepare isolated fixtures; no evaluation logic."""

import hashlib
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parent
DATA_FILES = ("order.json", "product_return_policy.json", "return_request.json")


def load_suite(path: Path | None = None) -> dict:
    suite = json.loads((path or ROOT / "golden_cases.json").read_text(encoding="utf-8"))
    names = [case["name"] for case in suite["cases"]]
    if len(set(names)) != len(names):
        raise ValueError("Golden case IDs must be unique.")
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
