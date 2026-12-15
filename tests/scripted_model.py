"""Offline model that exercises the real Strands event loop and tool schemas."""

import copy
import json

from strands.models.model import Model


class ScriptedModel(Model):
    def __init__(self, steps=()):
        self.steps = list(steps)
        self.calls = []

    def update_config(self, **model_config):
        pass

    def get_config(self):
        return {"model_id": "offline-scripted-model"}

    async def structured_output(self, output_model, prompt, **kwargs):
        raise AssertionError("Use the normal Strands structured-output tool loop.")
        yield  # pragma: no cover

    async def stream(self, messages, tool_specs=None, system_prompt=None, **kwargs):
        self.calls.append(copy.deepcopy(messages))
        if not self.steps:
            raise AssertionError("Unexpected model call: no scripted responses remain.")
        step = self.steps.pop(0)
        yield {"messageStart": {"role": "assistant"}}
        if "tool" in step:
            if step["tool"] not in {spec["name"] for spec in tool_specs or []}:
                raise AssertionError(f"Tool not registered: {step['tool']}")
            yield {"contentBlockStart": {"contentBlockIndex": 0, "start": {"toolUse": {
                "toolUseId": f"call-{len(self.calls)}", "name": step["tool"]}}}}
            yield {"contentBlockDelta": {"contentBlockIndex": 0,
                                         "delta": {"toolUse": {"input": json.dumps(step["input"])}}}}
            stop_reason = "tool_use"
        else:
            yield {"contentBlockStart": {"contentBlockIndex": 0, "start": {}}}
            yield {"contentBlockDelta": {"contentBlockIndex": 0, "delta": {"text": step["text"]}}}
            stop_reason = "end_turn"
        yield {"contentBlockStop": {"contentBlockIndex": 0}}
        yield {"messageStop": {"stopReason": stop_reason}}


def tool_call(name, **inputs):
    return {"tool": name, "input": inputs}
