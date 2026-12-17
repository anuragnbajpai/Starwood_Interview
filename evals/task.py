"""Run the actual assistant and return evidence for the SDK's evaluator."""

import copy
import shutil
import tempfile
from datetime import date
from pathlib import Path

from strands_evals import Case, eval_task

from app import SupportApplication
from model_config import safe_error_message
from tools import JsonRepository

from .suite import DATA_FILES, ROOT, apply_mutations, snapshot


def create_task(model_factory):
    @eval_task()
    def evaluate_conversation(case: Case[dict, dict]):
        # Every case owns its data and session; approved writes stay in this sandbox.
        with tempfile.TemporaryDirectory(prefix=f"strands-eval-{case.name}-") as temporary:
            directory = Path(temporary)
            for name in DATA_FILES:
                shutil.copyfile(ROOT / "fixtures" / name, directory / name)
            apply_mutations(directory, case.input.get("mutations", []))
            repository = JsonRepository(directory)
            application = SupportApplication(
                case.input["user_email"], repository, model_factory,
                today=lambda: date.fromisoformat(case.input["as_of"]),
            )
            turns = []
            for step in case.input["steps"]:
                apply_mutations(directory, step.get("mutations_before", []))
                before = snapshot(directory)
                requests_before = repository.return_requests()
                try:
                    response = application.chat(step["user"])
                except Exception as exc:
                    raise RuntimeError(safe_error_message(exc)) from exc
                agent = getattr(application, application.last_route)
                tool_calls = [block for message in agent.messages for block in message["content"]
                              if "toolUse" in block or "toolResult" in block]
                turns.append(copy.deepcopy({
                    "user": step["user"], "assistant": response, "route": application.last_route,
                    "tool_calls": tool_calls,
                    "selected_item": application.return_tools.selected_item,
                    "quote": application.return_tools.pending_quote,
                    "files_before": before, "files_after": snapshot(directory),
                    "return_requests_before": requests_before,
                    "return_requests_after": repository.return_requests(),
                }))
            return {"output": {"turns": turns}}

    return evaluate_conversation
