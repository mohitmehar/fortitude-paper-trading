"""The hosted model, behind the gateway's one-method ``ModelProvider`` (rule 3).

The worker has no model transport of its own. This adapts the agent's
``AnthropicTransport`` (the one module allowed to reach the hosted model API)
to ``fortitude_core.model_gateway.ModelProvider``: one forced tool, no other
tool, the reply's JSON handed back as text for the gateway to validate.

Two small-model jobs use it: the headline screen (``GatewayClassifier``) and the
draft label (``GatewayDraftChecker``), plus the fact-id ordering
(``GatewayWording``). None of them can place an order, and what the model wrote
is never stored or fed back into a prompt.
"""

from __future__ import annotations

import json
import time
from collections.abc import Mapping, Sequence
from typing import Any

import structlog

from fortitude_agent.config import AgentConfig
from fortitude_agent.cost import cost_usd, usd_to_paise
from fortitude_agent.transport import AnthropicTransport, ModelRequest, TransportError
from fortitude_core.model_gateway import (
    CallRecord,
    ModelProvider,
    ModelReply,
    ProviderTimeout,
    Tier,
)
from fortitude_worker.research.config import ResearchConfig
from fortitude_worker.research.gateway import GatewayContext

_log = structlog.get_logger()

_SYSTEM = "You are a labelling component. Answer only by calling the submit tool."


class _SmallModelTransport(AnthropicTransport):
    """The agent's transport minus ``temperature``.

    The current small model answers ``temperature`` with HTTP 400 ("deprecated for
    this model"), which the shared transport sends on every request. Our three
    calls are forced-tool labelling with a closed answer set, so they do not need
    it; and the agent's transport is another module's, so the fix is made here.
    """

    def build_payload(self, request: ModelRequest) -> dict[str, Any]:
        payload = super().build_payload(request)
        payload.pop("temperature", None)
        return payload


class AnthropicProvider:
    def __init__(self, cfg: AgentConfig, *, max_tokens: int = 300) -> None:
        self._cfg = cfg
        self._transport = _SmallModelTransport(cfg)
        self._max_tokens = max_tokens

    async def complete(
        self,
        *,
        model: str,
        prompt: str,
        schema: Mapping[str, Any],
        tools: Sequence[Mapping[str, Any]],
        timeout_s: int,
    ) -> ModelReply:
        _ = timeout_s  # the transport carries the configured timeout
        if tools:
            raise AssertionError("Module 5 model calls have no tools (rule 3)")
        request = ModelRequest(
            model=model,
            system=_SYSTEM,
            messages=[{"role": "user", "content": prompt}],
            tools=[
                {
                    "name": "submit",
                    "description": "Submit the answer.",
                    "input_schema": dict(schema),
                }
            ],
            tool_choice={"type": "tool", "name": "submit"},
            max_tokens=self._max_tokens,
        )
        started = time.monotonic()
        try:
            response = await self._transport.send(request)
        except TransportError as error:
            raise ProviderTimeout(str(error)) from error
        usd = cost_usd(
            "small",
            response.input_tokens,
            response.output_tokens,
            response.cache_read_tokens,
            self._cfg,
        )
        text = ""
        for block in response.blocks:
            if block.get("type") == "tool_use":
                text = json.dumps(block.get("input", {}))
                break
        return ModelReply(
            text=text,
            input_tokens=response.input_tokens,
            output_tokens=response.output_tokens,
            cache_read_tokens=response.cache_read_tokens,
            cost_paise=usd_to_paise(usd, self._cfg),
            latency_ms=int((time.monotonic() - started) * 1000),
        )


def build_gateway_context(
    cfg: ResearchConfig | None = None, *, task: str = "screen_headline"
) -> GatewayContext | None:
    """A live context, or ``None`` when no model is reachable (callers then fail closed).

    In production the worker holds no model key: it reaches the model through the
    agent's loopback bridge (``fortitude_core.net.model_bridge``) when
    ``MODEL_BRIDGE_TOKEN`` is set. A bridge provider is bound to one task, which
    is why ``task`` is named here. On a laptop with ``ANTHROPIC_API_KEY`` in
    ``.env`` and no bridge, the in-process transport is used as before.

    Spend is counted in this process and capped at ``AI_DAILY_COST_CAP_PAISE`` per
    UTC day. (Assumption: Module 5's calls are background work with no user, so the
    per-user ``ai_costs`` ledger is not the right place; ``ai_calls`` audit rows are
    written by the caller that owns a database transaction, not here.)
    """
    from datetime import UTC, datetime

    from fortitude_core.net.model_bridge import TIER_IDS, bridge_from_env

    cfg = cfg or ResearchConfig.from_env()
    agent_cfg = AgentConfig.from_env()
    bridge = bridge_from_env()
    provider: ModelProvider
    if bridge is not None:
        provider = bridge.provider(task)
    elif agent_cfg.gateway_ready:
        provider = AnthropicProvider(agent_cfg)
    else:
        return None
    ledger: dict[str, int] = {}

    def today() -> str:
        return datetime.now(UTC).date().isoformat()

    async def record(call: CallRecord) -> None:
        ledger[today()] = ledger.get(today(), 0) + call.cost_paise
        _log.info(
            "research.model_call",
            task=call.task,
            outcome=call.outcome,
            cost_paise=call.cost_paise,
            input_tokens=call.input_tokens,
            output_tokens=call.output_tokens,
        )

    if bridge is not None:
        ids = dict(TIER_IDS)  # the bridge maps a tier to its own configured id
    else:
        ids = {Tier.SMALL: agent_cfg.model_small or cfg.model_small}
    return GatewayContext(provider, ids, lambda: ledger.get(today(), 0), record)


__all__ = ["AnthropicProvider", "build_gateway_context"]
