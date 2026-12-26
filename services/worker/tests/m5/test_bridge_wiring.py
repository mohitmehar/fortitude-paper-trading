"""The worker reaches the model through the agent's bridge, holding no key of its own."""

from __future__ import annotations

import pytest

from fortitude_core.net.model_bridge import TIER_IDS, BridgeProvider
from fortitude_worker.research.provider import build_gateway_context


def test_with_a_bridge_token_the_headline_screen_uses_the_bridge(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("MODEL_BRIDGE_TOKEN", "unit-token")
    monkeypatch.delenv("MODEL_BRIDGE_URL", raising=False)
    ctx = build_gateway_context(task="screen_headline")
    assert ctx is not None
    assert isinstance(ctx.provider, BridgeProvider)
    assert ctx.model_ids == dict(TIER_IDS)


def test_with_neither_a_bridge_nor_a_key_there_is_no_classifier(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import fortitude_agent.config as agent_config

    monkeypatch.delenv("MODEL_BRIDGE_TOKEN", raising=False)
    monkeypatch.setattr(agent_config, "_ENV_CACHE", {})
    assert build_gateway_context(task="screen_headline") is None
