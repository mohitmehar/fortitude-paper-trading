"""The client side of the model bridge: a ``ModelProvider`` for a process with no key.

The api and the worker hold no model key (``infra/box/env-allowlist.yml``). They
reach the hosted model through the agent process's loopback bridge
(``fortitude_agent.bridge``), and this is the one class that does it. It speaks
the contract in :mod:`fortitude_core.model_gateway.bridge` and nothing else.

It is a ``ModelProvider``, so it sits *under* the gateway: ``structured`` still
decides the budget, validates the reply against its schema, retries once and
abstains. A bridge that is down, refuses, or times out is a ``ProviderTimeout``
and the caller abstains with a plain sentence; nothing is ever invented.

**Model ids.** A caller configures its gateway with ``model_ids = {SMALL: "small",
LARGE: "large"}`` (:data:`TIER_IDS`): the bridge maps a tier to the real id it is
configured with, so neither the api nor the worker needs to know one.

Configuration: ``MODEL_BRIDGE_URL`` (default loopback, port 8010) and
``MODEL_BRIDGE_TOKEN`` (a secret shared with the agent). Without the token the
bridge is "not configured" and :func:`bridge_from_env` returns ``None``.
"""

from __future__ import annotations

import os
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final

import httpx

from fortitude_core.model_gateway import ModelReply, ProviderTimeout, Tier
from fortitude_core.model_gateway.bridge import (
    BRIDGE_PATH,
    BRIDGE_TASKS,
    BridgeRefused,
    BridgeReply,
    BridgeRequest,
)

__all__ = ["DEFAULT_URL", "TIER_IDS", "BridgeClient", "BridgeProvider", "bridge_from_env"]

DEFAULT_URL: Final = "http://127.0.0.1:8010"
TIER_IDS: Final[Mapping[Tier, str]] = {Tier.SMALL: "small", Tier.LARGE: "large"}


@dataclass(frozen=True, slots=True)
class BridgeClient:
    """Where the bridge is and the token it wants. ``repr`` never shows the token."""

    url: str
    token: str
    timeout_s: int = 40

    def __repr__(self) -> str:
        return f"BridgeClient(url={self.url!r}, token=<set>)"

    def provider(
        self, task: str, *, transport: httpx.AsyncBaseTransport | None = None
    ) -> BridgeProvider:
        return BridgeProvider(self, task, transport=transport)


def bridge_from_env(env: Mapping[str, str] | None = None) -> BridgeClient | None:
    env = os.environ if env is None else env
    token = env.get("MODEL_BRIDGE_TOKEN", "").strip()
    if not token:
        return None
    url = env.get("MODEL_BRIDGE_URL", "").strip() or DEFAULT_URL
    host = httpx.URL(url).host
    if host not in ("127.0.0.1", "localhost", "::1"):
        # The bridge carries the model key's authority. It is never reached over
        # a network, only on the box it runs on.
        raise ValueError("MODEL_BRIDGE_URL must be a loopback address")
    return BridgeClient(url.rstrip("/"), token)


class BridgeProvider:
    """One task's calls, through the bridge. Holds no key and no model id."""

    def __init__(
        self,
        client: BridgeClient,
        task: str,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        if task not in BRIDGE_TASKS:
            raise ValueError(f"{task!r} is not a bridge task")
        self._client = client
        self._task = task
        self._transport = transport

    async def complete(
        self,
        *,
        model: str,
        prompt: str,
        schema: Mapping[str, Any],
        tools: Sequence[Mapping[str, Any]],
        timeout_s: int,
    ) -> ModelReply:
        if tools:
            # The bridge has no tools field at all; a caller passing one is a bug.
            raise AssertionError("bridge calls carry no tools (rule 3)")
        tier = model if model in ("small", "large") else "small"
        request = BridgeRequest(self._task, tier, prompt, schema)
        started = time.monotonic()
        try:
            async with httpx.AsyncClient(
                timeout=max(timeout_s, self._client.timeout_s), transport=self._transport
            ) as http:
                response = await http.post(
                    f"{self._client.url}{BRIDGE_PATH}",
                    json=request.to_json(),
                    headers={"authorization": f"Bearer {self._client.token}"},
                )
        except httpx.HTTPError as error:
            raise ProviderTimeout(f"model bridge unreachable: {type(error).__name__}") from error
        if response.status_code != 200:
            raise ProviderTimeout(f"model bridge answered {response.status_code}")
        try:
            reply = BridgeReply.parse(response.json())
        except (ValueError, BridgeRefused) as error:
            raise ProviderTimeout("model bridge reply was not understood") from error
        return ModelReply(
            text=reply.text,
            input_tokens=reply.input_tokens,
            output_tokens=reply.output_tokens,
            cache_read_tokens=reply.cache_read_tokens,
            cost_paise=reply.cost_paise,
            latency_ms=reply.latency_ms or int((time.monotonic() - started) * 1000),
        )
