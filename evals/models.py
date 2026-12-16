"""Observation only: live outputs are never replaced with golden responses."""

import copy
import json
import time

from strands.models.model import Model


class NoInferenceModel(Model):
    def update_config(self, **config):
        pass

    def get_config(self):
        return {"model_id": "contract-only-no-inference"}

    async def stream(self, *args, **kwargs):
        raise RuntimeError("Contract mode must not invoke a language model.")
        yield  # pragma: no cover

    async def structured_output(self, *args, **kwargs):
        raise RuntimeError("Contract mode must not invoke a language model.")
        yield  # pragma: no cover


class ObservedModel(Model):
    def __init__(self, delegate, role: str, observation: dict):
        self.delegate, self.role, self.observation = delegate, role, observation

    def update_config(self, **config):
        return self.delegate.update_config(**config)

    def get_config(self):
        return self.delegate.get_config()

    async def structured_output(self, *args, **kwargs):
        async for event in self.delegate.structured_output(*args, **kwargs):
            yield event

    async def stream(self, messages, tool_specs=None, system_prompt=None, **kwargs):
        observation = self.observation
        if time.monotonic() > observation["deadline"]:
            raise TimeoutError("The golden case exceeded its time budget.")
        if len(observation["calls"]) >= observation["max_model_calls"]:
            raise RuntimeError("The golden case exceeded its model-call budget.")
        payload = json.dumps(messages, ensure_ascii=False)
        for marker in observation["markers"]:
            if marker in payload:
                observation["seen_markers"].add(marker)
        observation["calls"].append({"agent": self.role, "messages": copy.deepcopy(messages)})
        async for event in self.delegate.stream(messages, tool_specs, system_prompt, **kwargs):
            if time.monotonic() > observation["deadline"]:
                raise TimeoutError("The golden case exceeded its time budget.")
            yield event


def collect_tool_calls(application, roles: set[str]) -> list[dict]:
    calls = []
    for role in ("query_rewriter", "orchestrator", "query_agent", "return_agent"):
        if role not in roles:
            continue
        by_id = {}
        for message in getattr(application, role).messages:
            for block in message["content"]:
                if "toolUse" in block:
                    tool = block["toolUse"]
                    entry = {"agent": role, "name": tool["name"], "input": tool["input"], "result": None}
                    by_id[tool["toolUseId"]] = entry
                    calls.append(entry)
                if "toolResult" in block:
                    result = block["toolResult"]
                    if result["toolUseId"] in by_id:
                        entry = by_id[result["toolUseId"]]
                        entry["sdk_status"] = result["status"]
                        for content in result["content"]:
                            if "json" in content:
                                entry["result"] = content["json"]
                                break
                            if "text" in content:
                                try:
                                    entry["result"] = json.loads(content["text"])
                                except (ValueError, TypeError):
                                    entry["result"] = content["text"]
        # Structured-output tool calls are useful evidence, but are not domain tools.
    return copy.deepcopy(calls)
