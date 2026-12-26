"""``--live`` for the read-back suite: the same phrases through the real model.

An adapter from the gateway's one-method ``ModelProvider`` to the agent service's
``AnthropicTransport`` (the one module allowed to reach the hosted model API).
It forces a single tool call whose input is the reply schema, which is how a
structured reply is obtained, and returns the tool input as JSON text.

(Assumption) Written but not run: there is no ANTHROPIC_API_KEY in the build
environment. The first live run is the real measurement of the golden set.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "services" / "agent") not in sys.path:
    sys.path.insert(0, str(ROOT / "services" / "agent"))

from evals.live_transport import EvalTransport  # noqa: E402
from fortitude_agent.config import AgentConfig  # noqa: E402
from fortitude_agent.transport import ModelRequest  # noqa: E402
from fortitude_core.model_gateway import ModelReply  # noqa: E402


class LiveRulesProvider:
    def __init__(self, cfg: AgentConfig) -> None:
        self._transport = EvalTransport(cfg)
        self._max_tokens = 2000
        self.calls = 0

    async def complete(
        self,
        *,
        model: str,
        prompt: str,
        schema: Mapping[str, Any],
        tools: Sequence[Mapping[str, Any]],
        timeout_s: int,
    ) -> ModelReply:
        _ = timeout_s
        assert not tools, "the rules parser has no tools (rule 3)"
        self.calls += 1
        request = ModelRequest(
            model=model,
            system=prompt,
            messages=[{"role": "user", "content": "Answer now by calling the tool."}],
            tools=[
                {
                    "name": "submit",
                    "description": "Submit the parsed rules.",
                    "input_schema": dict(schema),
                }
            ],
            tool_choice={"type": "tool", "name": "submit"},
            max_tokens=self._max_tokens,
        )
        response = await self._transport.send(request)
        for block in response.blocks:
            if block.get("type") == "tool_use":
                return ModelReply(
                    text=json.dumps(block.get("input", {})),
                    input_tokens=response.input_tokens,
                    output_tokens=response.output_tokens,
                    cache_read_tokens=response.cache_read_tokens,
                )
        return ModelReply(text="")
