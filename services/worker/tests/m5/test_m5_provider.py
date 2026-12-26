"""The live model adapter, against a mock transport. No socket, no key that works."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from fortitude_agent.config import AgentConfig
from fortitude_core.model_gateway import Tier
from fortitude_worker.news.screen import screen_text
from fortitude_worker.research.gateway import GatewayClassifier, GatewayContext
from fortitude_worker.research.provider import AnthropicProvider, _SmallModelTransport

KEY_FOR_TEST = "test-key-not-real"


def _cfg() -> AgentConfig:
    return AgentConfig.from_env({"ANTHROPIC_API_KEY": KEY_FOR_TEST, "ANTHROPIC_MODEL_SMALL": "m"})


def _provider(seen: list[dict[str, Any]], verdict: str) -> AnthropicProvider:
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        body = {
            "content": [
                {
                    "type": "tool_use",
                    "id": "t",
                    "name": "submit",
                    "input": {"verdict": verdict, "reason_code": "x"},
                }
            ],
            "usage": {"input_tokens": 800, "output_tokens": 60},
        }
        return httpx.Response(200, json=body)

    provider = AnthropicProvider(_cfg())
    provider._transport = _SmallModelTransport(
        _cfg(), client=httpx.AsyncClient(transport=httpx.MockTransport(handler))
    )
    return provider


async def test_request_has_one_forced_tool_and_no_temperature() -> None:
    seen: list[dict[str, Any]] = []
    ctx = GatewayContext(_provider(seen, "clean"), {Tier.SMALL: "m"}, lambda: 0, _noop)
    assert (
        await GatewayClassifier(ctx).classify("Gold slips as dollar firms", "gdelt_title")
        == "clean"
    )
    sent = seen[0]
    assert "temperature" not in sent  # the small model answers it with HTTP 400
    assert [t["name"] for t in sent["tools"]] == ["submit"]
    assert sent["tool_choice"] == {"type": "tool", "name": "submit"}


async def test_a_suspicious_verdict_quarantines_the_headline() -> None:
    ctx = GatewayContext(_provider([], "suspicious"), {Tier.SMALL: "m"}, lambda: 0, _noop)
    res = await screen_text("Gold slips as dollar firms", "gdelt_title", GatewayClassifier(ctx))
    assert not res.clean
    assert res.reason_code == "classifier_flagged"


async def test_the_provider_refuses_a_tool_list() -> None:
    provider = _provider([], "clean")
    with pytest.raises(AssertionError):
        await provider.complete(
            model="m", prompt="p", schema={}, tools=[{"name": "x"}], timeout_s=1
        )


async def _noop(_record: object) -> None:
    return None
