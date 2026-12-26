"""The transport the live evals use: the production one, made to work, and metered.

Why this is not just ``AnthropicTransport``: against the two models in ``.env``
(claude-haiku-5-5, claude-sonnet-5-5) the production transport is rejected with
HTTP 400 on every call. Haiku 5.5 refuses ``temperature``; Sonnet 5.5 refuses
``temperature`` and a forced ``tool_choice`` (``tool`` / ``any``). This file
rewrites the request in the eval harness only - it does not touch
``services/agent`` - and records the finding in docs/OPEN-QUESTIONS.md Q26.

What it changes, and nothing else:
  * drops ``temperature``;
  * where the model refuses a forced tool_choice, sends ``auto`` and adds one
    sentence to the system prompt telling it to answer by calling the tool;
  * raises ``max_tokens`` to ``MIN_MAX_TOKENS`` because thinking tokens count
    against it (a reply truncated by thinking is a measurement artefact).
It adds no tool, no code execution, nothing the model wrote is fed back (rule 3).

The meter records the real ``usage`` per model so cost is measured, not estimated.
The key is read by ``AgentConfig`` and never printed or stored here (rule 12).
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from fortitude_agent.config import AgentConfig
from fortitude_agent.transport import AnthropicTransport, ModelRequest, ModelResponse

MIN_MAX_TOKENS = 4000
FX_PAISE_PER_USD = 8800  # Assumption, matches AI_COST_FX_PAISE_PER_USD
# USD per million tokens, Anthropic list price (cached from the claude-api skill,
# 2026-11-03). (input, output, cache_read, cache_write = 1.25x input)
PRICES: dict[str, tuple[Decimal, Decimal, Decimal]] = {
    "claude-haiku-5-5": (Decimal("0.10"), Decimal("0.50"), Decimal("0.01")),
    "claude-sonnet-5-5": (Decimal("2.00"), Decimal("10.00"), Decimal("0.10")),
    "claude-sonnet-5-6": (Decimal("2.00"), Decimal("10.00"), Decimal("0.10")),
}
_NO_FORCED_TOOL = ("claude-sonnet-5-5", "claude-sonnet-5-6")


@dataclass
class Usage:
    calls: int = 0
    input: int = 0
    output: int = 0
    cache_read: int = 0
    cache_write: int = 0

    def usd(self, model: str) -> Decimal:
        pin, pout, pread = PRICES[model]
        return (
            Decimal(self.input) * pin
            + Decimal(self.cache_write) * pin * Decimal("1.25")
            + Decimal(self.cache_read) * pread
            + Decimal(self.output) * pout
        ) / Decimal(1_000_000)


class Meter:
    def __init__(self) -> None:
        self.by_model: dict[str, Usage] = defaultdict(Usage)
        self.failures = 0

    def mark(self) -> dict[str, Usage]:
        return {m: Usage(**vars(u)) for m, u in self.by_model.items()}

    def since(self, mark: dict[str, Usage]) -> dict[str, Usage]:
        out: dict[str, Usage] = {}
        for m, u in self.by_model.items():
            b = mark.get(m, Usage())
            d = Usage(*(getattr(u, k) - getattr(b, k) for k in vars(u)))
            if d.calls:
                out[m] = d
        return out


METER = Meter()
_current_model: list[str] = [""]


class EvalTransport(AnthropicTransport):
    def build_payload(self, request: ModelRequest) -> dict[str, Any]:
        body = super().build_payload(request)
        body.pop("temperature", None)
        body["max_tokens"] = max(body["max_tokens"], MIN_MAX_TOKENS)
        if request.model in _NO_FORCED_TOOL and body["tool_choice"].get("type") in ("tool", "any"):
            body["tool_choice"] = {"type": "auto"}
            body["system"][0]["text"] += (
                "\n\nAnswer only by calling the provided tool. Do not reply with plain text."
            )
        return body

    @staticmethod
    def parse(body: dict[str, Any]) -> ModelResponse:
        u = body.get("usage") or {}
        m = METER.by_model[str(body.get("model", ""))]
        m.calls += 1
        m.input += int(u.get("input_tokens", 0))
        m.output += int(u.get("output_tokens", 0))
        m.cache_read += int(u.get("cache_read_input_tokens", 0))
        m.cache_write += int(u.get("cache_creation_input_tokens", 0))
        return AnthropicTransport.parse(body)


def live_config(model: str) -> AgentConfig:
    """The real config with BOTH tiers pinned to one model, so a run measures that model."""
    from dataclasses import replace

    pin, pout, _ = PRICES[model]
    base = AgentConfig.from_env()
    return replace(
        base,
        model_small=model,
        model_large=model,
        small_input_usd_per_mtok=pin,
        large_input_usd_per_mtok=pin,
        small_output_usd_per_mtok=pout,
        large_output_usd_per_mtok=pout,
    )
