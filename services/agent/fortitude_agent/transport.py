"""How a request reaches a model: one real transport, and the doubles the tests use.

``AnthropicTransport`` is the **only** module in this service that opens a
network connection (``test_only_transport_touches_network`` pins that). It
holds no key of its own: the key comes from ``AgentConfig`` and never appears
in a log line, an exception message or a ``repr``.

Nothing here has run against the live API (there is no key in the build
environment). Its request shape and response parsing are covered by tests
against an ``httpx.MockTransport``; ``test_live_gateway_smoke`` runs the real
thing the moment ``ANTHROPIC_API_KEY`` is set and skips otherwise.
"""

from __future__ import annotations

import asyncio
from collections import deque
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol

import httpx

from fortitude_agent.config import AgentConfig


class TransportError(Exception):
    """The model call failed. The message never contains the key or the prompt."""


@dataclass(frozen=True, slots=True)
class ModelRequest:
    model: str
    system: str
    messages: list[dict[str, Any]]
    tools: list[dict[str, Any]]
    tool_choice: dict[str, Any]
    max_tokens: int


@dataclass(frozen=True, slots=True)
class ModelResponse:
    blocks: list[dict[str, Any]]
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0


class Transport(Protocol):
    async def send(self, request: ModelRequest) -> ModelResponse: ...


def tool_use(name: str, payload: dict[str, Any], *, tool_id: str = "toolu_1") -> dict[str, Any]:
    return {"type": "tool_use", "id": tool_id, "name": name, "input": payload}


def submit_response(
    payload: dict[str, Any], *, input_tokens: int = 1500, output_tokens: int = 300
) -> ModelResponse:
    """A recorded model reply that answers through the ``submit`` tool."""
    return ModelResponse(
        blocks=[tool_use("submit", payload)],
        input_tokens=input_tokens,
        output_tokens=output_tokens,
    )


@dataclass(slots=True)
class ScriptedTransport:
    """Plays back recorded replies in order. Records the requests it was sent."""

    replies: deque[ModelResponse | Exception] = field(default_factory=deque)
    seen: list[ModelRequest] = field(default_factory=list)

    @classmethod
    def of(cls, *replies: ModelResponse | Exception) -> ScriptedTransport:
        return cls(replies=deque(replies))

    async def send(self, request: ModelRequest) -> ModelResponse:
        self.seen.append(request)
        if not self.replies:
            raise TransportError("scripted transport has no more replies")
        nxt = self.replies.popleft()
        if isinstance(nxt, Exception):
            raise nxt
        return nxt


class AnthropicTransport:
    """The Messages API over httpx, with prompt caching on the system prompt."""

    def __init__(self, cfg: AgentConfig, *, client: httpx.AsyncClient | None = None) -> None:
        if not cfg.gateway_ready:
            raise TransportError("no ANTHROPIC_API_KEY is configured")
        self._cfg = cfg
        self._client = client or httpx.AsyncClient(timeout=cfg.timeout_seconds)

    def build_payload(self, request: ModelRequest) -> dict[str, Any]:
        # No `temperature`. Both models we run reject a non-default sampling
        # parameter with a 400, so sending temperature=0 - which reads like the
        # safe, deterministic choice - made every call fail. The agent service
        # could not make one real request until this was removed, and nothing
        # caught it because every test ran against recorded replies.
        return {
            "model": request.model,
            "max_tokens": request.max_tokens,
            "system": [
                {
                    "type": "text",
                    "text": request.system,
                    "cache_control": {"type": "ephemeral"},
                }
            ],
            "messages": request.messages,
            "tools": request.tools,
            "tool_choice": request.tool_choice,
        }

    @staticmethod
    def parse(body: dict[str, Any]) -> ModelResponse:
        usage = body.get("usage") or {}
        blocks = body.get("content")
        if not isinstance(blocks, list):
            raise TransportError("the reply had no content")
        return ModelResponse(
            blocks=[b for b in blocks if isinstance(b, dict)],
            input_tokens=int(usage.get("input_tokens", 0)),
            output_tokens=int(usage.get("output_tokens", 0)),
            cache_read_tokens=int(usage.get("cache_read_input_tokens", 0)),
        )

    async def send(self, request: ModelRequest) -> ModelResponse:
        headers = {
            "x-api-key": self._cfg.anthropic_api_key,
            "anthropic-version": self._cfg.api_version,
            "content-type": "application/json",
        }
        last = "unknown"
        for attempt in range(self._cfg.max_retries + 1):
            try:
                response = await self._client.post(
                    self._cfg.api_url, json=self.build_payload(request), headers=headers
                )
            except httpx.HTTPError as error:
                last = type(error).__name__
            else:
                if response.status_code == 200:
                    return self.parse(response.json())
                last = f"http {response.status_code}"
                if response.status_code not in (408, 429, 500, 502, 503, 529):
                    break
            if attempt < self._cfg.max_retries:
                await asyncio.sleep(min(2**attempt, 4))
        raise TransportError(f"model call failed: {last}")


def tool_names(blocks: Sequence[dict[str, Any]]) -> list[str]:
    return [str(b.get("name")) for b in blocks if b.get("type") == "tool_use"]
