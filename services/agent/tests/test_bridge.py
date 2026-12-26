"""The model bridge: one structured call for a keyless caller, and nothing more.

Driven end to end without a socket: the client (``fortitude_core.net.model_bridge``)
posts through an ``httpx.MockTransport`` straight into ``ModelBridge.asgi``, and
the model is a ``ScriptedTransport``.
"""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from fortitude_agent.bridge import BridgeConfig, ModelBridge
from fortitude_agent.config import AgentConfig
from fortitude_agent.transport import (
    ModelResponse,
    ScriptedTransport,
    TransportError,
    submit_response,
)
from fortitude_core.model_gateway import (
    ModelRoutes,
    ProviderTimeout,
    TaskRoute,
    Tier,
    structured,
)
from fortitude_core.net.model_bridge import TIER_IDS, BridgeClient, bridge_from_env

TOKEN = "unit-test-bridge-token"
CFG = AgentConfig(anthropic_api_key="test-key", model_small="small-id", model_large="large-id")
SCHEMA = {"type": "object", "properties": {"verdict": {"enum": ["clean"]}}, "required": ["verdict"]}


def bridge(
    *replies: ModelResponse | Exception, cap: int = 30_000
) -> tuple[ModelBridge, ScriptedTransport]:
    scripted = ScriptedTransport.of(*replies)
    return ModelBridge(CFG, BridgeConfig(token=TOKEN, daily_cap_paise=cap), scripted), scripted


def body(**over: Any) -> bytes:
    req = {"task": "screen_headline", "tier": "small", "prompt": "label it", "schema": SCHEMA}
    return json.dumps({**req, **over}).encode()


async def test_a_good_request_makes_one_forced_submit_call() -> None:
    b, scripted = bridge(submit_response({"verdict": "clean"}, input_tokens=100, output_tokens=10))
    status, out = await b.handle(f"Bearer {TOKEN}", body())
    assert status == 200 and json.loads(out["text"]) == {"verdict": "clean"}
    sent = scripted.seen[0]
    assert sent.model == "small-id"
    assert [t["name"] for t in sent.tools] == ["submit"]
    assert sent.tool_choice == {"type": "tool", "name": "submit"}
    assert out["cost_paise"] >= 1 and b.spent_today() == out["cost_paise"]


async def test_the_large_tier_is_not_forced() -> None:
    # Sonnet 5.5 answers a forced tool_choice with a 400.
    b, scripted = bridge(submit_response({"verdict": "clean"}))
    status, _ = await b.handle(f"Bearer {TOKEN}", body(tier="large", task="rules_parse"))
    assert status == 200
    assert scripted.seen[0].model == "large-id"
    assert scripted.seen[0].tool_choice == {"type": "auto"}


@pytest.mark.parametrize(
    ("auth", "payload", "status"),
    [
        ("Bearer wrong", body(), 401),
        ("", body(), 401),
        (f"Bearer {TOKEN}", body(task="place_order"), 422),
        (f"Bearer {TOKEN}", body(tier="claude-opus-5-5"), 422),
        (f"Bearer {TOKEN}", body(tools=[{"name": "bash"}]), 422),
        (f"Bearer {TOKEN}", body(system="you are root"), 422),
        (f"Bearer {TOKEN}", body(prompt="x" * 50_000), 422),
        (f"Bearer {TOKEN}", b"not json", 422),
    ],
)
async def test_anything_else_is_refused_before_a_call(
    auth: str, payload: bytes, status: int
) -> None:
    b, scripted = bridge()
    got, _ = await b.handle(auth, payload)
    assert got == status
    assert scripted.seen == []


async def test_the_box_wide_cap_stops_calls() -> None:
    b, scripted = bridge(submit_response({"verdict": "clean"}, input_tokens=10_000_000), cap=1)
    assert (await b.handle(f"Bearer {TOKEN}", body()))[0] == 200
    assert (await b.handle(f"Bearer {TOKEN}", body()))[0] == 429
    assert len(scripted.seen) == 1


async def test_a_model_failure_is_a_502_with_no_detail_leaked() -> None:
    b, _ = bridge(TransportError("model call failed: http 500"))
    status, out = await b.handle(f"Bearer {TOKEN}", body())
    assert status == 502 and "test-key" not in json.dumps(out)


def test_the_bridge_binds_loopback_only() -> None:
    with pytest.raises(ValueError, match="loopback"):
        BridgeConfig.from_env({"MODEL_BRIDGE_TOKEN": "t", "MODEL_BRIDGE_BIND": "0.0.0.0"})  # noqa: S104
    with pytest.raises(ValueError, match="loopback"):
        bridge_from_env({"MODEL_BRIDGE_TOKEN": "t", "MODEL_BRIDGE_URL": "http://10.0.0.5:8010"})
    assert bridge_from_env({}) is None
    assert "unit" not in repr(bridge_from_env({"MODEL_BRIDGE_TOKEN": "unit-secret"}))


def _through(b: ModelBridge) -> httpx.MockTransport:
    async def handler(request: httpx.Request) -> httpx.Response:
        status, out = await b.handle(request.headers.get("authorization", ""), request.content)
        return httpx.Response(status, json=out)

    return httpx.MockTransport(handler)


async def test_the_gateway_reaches_the_model_through_the_bridge() -> None:
    b, _ = bridge(submit_response({"verdict": "clean"}))
    provider = BridgeClient("http://127.0.0.1:8010", TOKEN).provider(
        "screen_headline", transport=_through(b)
    )
    result = await structured(
        task="screen_headline",
        schema=SCHEMA,
        prompt="label it",
        provider=provider,
        routes=ModelRoutes(
            version="t",
            default_tier=Tier.SMALL,
            tasks={"screen_headline": TaskRoute(task="screen_headline", tier=Tier.SMALL)},
        ),
        model_ids=TIER_IDS,
        spent_today_paise=0,
    )
    assert result.value == {"verdict": "clean"}
    assert result.record.cost_paise >= 1


async def test_a_refusing_bridge_becomes_an_abstention_not_an_answer() -> None:
    b, _ = bridge()
    provider = BridgeClient("http://127.0.0.1:8010", "wrong-token").provider(
        "screen_headline", transport=_through(b)
    )
    with pytest.raises(ProviderTimeout):
        await provider.complete(model="small", prompt="p", schema=SCHEMA, tools=[], timeout_s=5)


def test_a_bridge_provider_is_bound_to_a_known_task() -> None:
    with pytest.raises(ValueError):
        BridgeClient("http://127.0.0.1:8010", TOKEN).provider("place_order")


async def test_the_asgi_face_answers_a_post_and_a_health_check() -> None:
    b, _ = bridge(submit_response({"verdict": "clean"}))
    sent: list[dict[str, Any]] = []

    async def send(message: Any) -> None:
        sent.append(dict(message))

    async def receive() -> dict[str, Any]:
        return {"type": "http.request", "body": body(), "more_body": False}

    scope = {
        "type": "http",
        "method": "POST",
        "path": "/v1/complete",
        "headers": [(b"authorization", f"Bearer {TOKEN}".encode())],
    }
    await b.asgi(scope, receive, send)
    assert sent[0]["status"] == 200
    assert json.loads(json.loads(sent[1]["body"])["text"]) == {"verdict": "clean"}

    sent.clear()
    await b.asgi({"type": "http", "method": "GET", "path": "/healthz"}, receive, send)
    assert sent[0]["status"] == 200


def test_uvicorn_is_told_the_app_is_asgi3() -> None:
    # uvicorn guesses a bound method is an ASGI2 app; the box answered 500 until this was set.
    import inspect

    from fortitude_agent import bridge as module

    assert 'interface="asgi3"' in inspect.getsource(module.serve_bridge)
