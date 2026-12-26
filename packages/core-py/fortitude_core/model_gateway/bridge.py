"""The model bridge's wire contract: how a process with no model key asks for one call.

The model key lives in the agent service and nowhere else (``infra/box/
env-allowlist.yml``, ``exclusive``). The api has to read a plain-words rule back
and answer "Ask Kisa"; the worker has to screen headlines. Neither may hold the
key, so the agent process serves one loopback-only route that makes **one
structured call** on their behalf, and this module is the shape of that route.

What the bridge can be asked for is deliberately less than what the gateway can
do, not more:

* **A task from a closed list** (:data:`BRIDGE_TASKS`). An unknown task is
  refused before anything is sent.
* **A tier, never a model id.** The bridge maps ``small``/``large`` to its own
  configured ids, so a caller cannot pick an expensive model.
* **One prompt and one output schema.** There is no ``tools`` field, no system
  prompt field and no message history: the bridge sends a single forced
  ``submit`` tool whose input schema is the output schema, and nothing else. The
  caller's gateway (``structured``) still validates the reply and abstains on
  failure; the bridge only carries it.
* **A size limit** on the prompt and the schema, and a bearer token.

Nothing here opens a connection. The client is ``fortitude_core.net.model_bridge``;
the server is ``fortitude_agent.bridge``.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Final

__all__ = [
    "BRIDGE_PATH",
    "BRIDGE_TASKS",
    "MAX_PROMPT_CHARS",
    "MAX_SCHEMA_CHARS",
    "BridgeRefused",
    "BridgeReply",
    "BridgeRequest",
]

BRIDGE_PATH: Final = "/v1/complete"

#: Every task a caller may ask the bridge for. Each is read-only labelling or
#: wording over facts code computed; none can place, change or cancel anything.
BRIDGE_TASKS: Final = frozenset(
    {
        "rules_parse",  # Module 8: his typed words -> rule_parse.v1 (code assembles the rule)
        "kisa_answer",  # Ask Kisa: order code-computed facts into an answer (kisa_reply.v1)
        "kisa_topic",  # Ask Kisa: one topic from a fixed list when code cannot tell (kisa_topic.v1)
        "chat_intent",  # Chat trade: label his message (chat_intent.v1); code builds any card
        "screen_headline",  # Module 5 H2 step D: clean | suspicious
        "research_draft_check",  # Module 5 H3 layer 3: facts_only | direction | target | other
        "research_timeline",  # Module 5 D6: order fact ids; code writes every sentence
    }
)

#: (Assumption) generous for a fact pack, small enough that a runaway caller
#: cannot send a novel. Rule parsing prompts are about 6k characters.
MAX_PROMPT_CHARS: Final = 40_000
MAX_SCHEMA_CHARS: Final = 20_000


class BridgeRefused(ValueError):
    """The request is not one the bridge will make. The message is code-written."""


@dataclass(frozen=True, slots=True)
class BridgeRequest:
    task: str
    tier: str
    prompt: str
    schema: Mapping[str, Any]
    max_tokens: int = 800

    def to_json(self) -> dict[str, Any]:
        return {
            "task": self.task,
            "tier": self.tier,
            "prompt": self.prompt,
            "schema": dict(self.schema),
            "max_tokens": self.max_tokens,
        }

    @classmethod
    def parse(cls, body: object) -> BridgeRequest:
        """Validate a request body. Raises :class:`BridgeRefused` with a plain reason."""
        import json

        if not isinstance(body, dict):
            raise BridgeRefused("the body must be a JSON object")
        allowed = {"task", "tier", "prompt", "schema", "max_tokens"}
        extra = set(body) - allowed
        if extra:
            # A `tools`, `system` or `messages` key is a caller asking for more
            # than one structured call. Refused by name, not ignored.
            raise BridgeRefused(f"unexpected fields: {', '.join(sorted(extra))}")
        task, tier, prompt, schema = (
            body.get("task"),
            body.get("tier"),
            body.get("prompt"),
            body.get("schema"),
        )
        max_tokens = body.get("max_tokens", 800)
        if task not in BRIDGE_TASKS:
            raise BridgeRefused("that task is not one the bridge makes")
        if tier not in ("small", "large"):
            raise BridgeRefused("tier must be small or large")
        if not isinstance(prompt, str) or not prompt or len(prompt) > MAX_PROMPT_CHARS:
            raise BridgeRefused("the prompt is missing or too long")
        if not isinstance(schema, dict) or schema.get("type") != "object":
            raise BridgeRefused("the schema must be a JSON object schema")
        if len(json.dumps(schema)) > MAX_SCHEMA_CHARS:
            raise BridgeRefused("the schema is too long")
        if not isinstance(max_tokens, int) or not 1 <= max_tokens <= 2000:
            raise BridgeRefused("max_tokens must be between 1 and 2000")
        return cls(str(task), str(tier), prompt, schema, max_tokens)


@dataclass(frozen=True, slots=True)
class BridgeReply:
    """The reply's JSON as text (the gateway validates it), plus what it cost."""

    text: str
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cost_paise: int = 0
    latency_ms: int = 0

    def to_json(self) -> dict[str, Any]:
        return {
            "text": self.text,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "cache_read_tokens": self.cache_read_tokens,
            "cost_paise": self.cost_paise,
            "latency_ms": self.latency_ms,
        }

    @classmethod
    def parse(cls, body: object) -> BridgeReply:
        if not isinstance(body, dict) or not isinstance(body.get("text"), str):
            raise BridgeRefused("the bridge reply was not understood")

        def n(name: str) -> int:
            value = body.get(name, 0)
            return value if isinstance(value, int) and value >= 0 else 0

        return cls(
            text=body["text"],
            input_tokens=n("input_tokens"),
            output_tokens=n("output_tokens"),
            cache_read_tokens=n("cache_read_tokens"),
            cost_paise=n("cost_paise"),
            latency_ms=n("latency_ms"),
        )
