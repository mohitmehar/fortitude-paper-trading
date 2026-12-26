"""``structured()``: one model call, a schema-valid object, or an ``Abstain``.

Spec 01's model gateway skeleton. The shape is:

1. check the daily cost cap first — a call that cannot be afforded is not made;
2. pick the tier from the routing file, and the model ID from config;
3. send structured-output only, with read-only tools and no tool *type*;
4. validate the reply against the schema. One retry carrying the validation
   error, then ``Abstain(invalid_output)``;
5. record one ``ai_calls`` row and update ``ai_costs``, whatever happened.

**Nothing here raises on a model's behalf.** Every failure becomes an
``Abstain`` with a reason, because rule 3 says every number comes from code and
an exception invites a caller to substitute a default — and a default here is a
number the trader would act on.

**The provider is a protocol.** :class:`ModelProvider` has one method. The
Anthropic SDK implementation is not in this module and is not in Module 1: the
day-3 test has not run (OPEN-QUESTIONS Q6), there is no API key in this
environment, and a call costs real money. What is here is the machinery around
the call, tested against :class:`RecordingProvider` — which is also what spec
01's acceptance test 3 means by "a recording provider shows no code-execution
tool type is sent".

**Nothing the model wrote is stored and fed back** (rule 3). ``ai_calls.output``
is audit only, and ``.importlinter``'s ``prompts-no-model-output`` contract
forbids prompt builders from importing the repository that reads it.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol

from fortitude_core.model_gateway.routes import ModelRoutes
from fortitude_core.model_gateway.spend import SpendOutcome, decide
from fortitude_core.model_gateway.tools import (
    ToolRegistry,
    assert_no_forbidden_tool_types,
)
from fortitude_core.model_gateway.types import (
    Abstain,
    AbstainReason,
    FactsBundle,
    Tier,
    UntrustedText,
    untrusted_block,
)

__all__ = [
    "CallRecord",
    "ModelProvider",
    "ModelReply",
    "ProviderTimeout",
    "RecordingProvider",
    "StructuredCall",
    "structured",
]


class ProviderTimeout(Exception):
    """The provider did not answer in time. Mapped to ``Abstain(timeout)``."""


@dataclass(frozen=True, slots=True)
class ModelReply:
    """What a provider returns: text, and what it cost.

    ``text`` is the raw body. It is parsed and validated here and then kept only
    on the ``ai_calls`` row, never returned to a caller as text — spec 01: the
    trader sees "fixed wording, never raw model text".
    """

    text: str
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cost_paise: int = 0
    latency_ms: int = 0


class ModelProvider(Protocol):
    """One hosted model, behind one method.

    Narrow on purpose. A provider that could be asked for anything else is a
    provider through which a future feature could ask for a tool call, a
    streamed response, or a system prompt built somewhere other than here.
    """

    async def complete(
        self,
        *,
        model: str,
        prompt: str,
        schema: Mapping[str, Any],
        tools: Sequence[Mapping[str, Any]],
        timeout_s: int,
    ) -> ModelReply: ...


@dataclass
class RecordingProvider:
    """A provider that records what it was asked and replies from a script.

    Not a mock: it answers. That is what lets a test assert "two invalid replies
    produce Abstain(invalid_output)" rather than "the gateway called the provider
    twice".

    ``requests`` is what spec 01's acceptance test 3 inspects to prove no
    code-execution tool type was sent.
    """

    replies: list[str | Exception] = field(default_factory=list)
    requests: list[dict[str, Any]] = field(default_factory=list)
    cost_paise: int = 12

    async def complete(
        self,
        *,
        model: str,
        prompt: str,
        schema: Mapping[str, Any],
        tools: Sequence[Mapping[str, Any]],
        timeout_s: int,
    ) -> ModelReply:
        self.requests.append(
            {
                "model": model,
                "prompt": prompt,
                "schema": dict(schema),
                "tools": [dict(tool) for tool in tools],
                "timeout_s": timeout_s,
            }
        )
        if not self.replies:
            raise AssertionError("RecordingProvider ran out of scripted replies")

        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return ModelReply(text=reply, cost_paise=self.cost_paise, output_tokens=42)


@dataclass(frozen=True, slots=True)
class CallRecord:
    """What the caller must write to ``ai_calls`` and add to ``ai_costs``.

    Returned rather than written here, so that the row lands in the caller's
    transaction. Rule 6's pattern: the record and the thing it records commit
    together or not at all.
    """

    task: str
    model: str
    tier: Tier
    outcome: str
    """Matches ``ai_calls.outcome``: ok, abstain, invalid, error, capped."""

    cost_paise: int
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    latency_ms: int = 0
    schema_name: str | None = None
    prompt_version: str = "unversioned"
    output: Mapping[str, Any] | None = None
    """Audit only (rule 3). No prompt builder may read this."""

    attempts: int = 1


@dataclass(frozen=True, slots=True)
class StructuredCall:
    """The result of :func:`structured`: a value or an ``Abstain``, plus the row.

    One object rather than a tuple because the record must not be optional. A
    caller that forgot to write it would leave a call unaudited and the daily
    cap under-counted, and an unused tuple element is easy to forget.
    """

    value: Mapping[str, Any] | None
    abstain: Abstain | None
    record: CallRecord

    @property
    def ok(self) -> bool:
        return self.abstain is None


def _validate(text: str, schema: Mapping[str, Any]) -> tuple[Mapping[str, Any] | None, str]:
    """Parse and check a reply. Returns ``(value, error)``; one is always empty.

    A deliberately small check: the reply must be a JSON object, every required
    key must be present, and no key outside the schema's properties may appear.
    That last one is the part that matters — an extra key is a model answering a
    question it was not asked, and in a read-back it would be a number nobody
    validated.

    Not jsonschema: this validates the *envelope*, and the card schemas in
    ``packages/schemas`` do the real validation downstream (rule 4). Two
    validators with one job between them would disagree.
    """
    try:
        parsed: Any = json.loads(text)
    except json.JSONDecodeError as error:
        return None, f"not JSON: {error}"

    if not isinstance(parsed, dict):
        return None, f"expected a JSON object, got {type(parsed).__name__}"

    properties = schema.get("properties") or {}
    required = schema.get("required") or list(properties)

    missing = [key for key in required if key not in parsed]
    if missing:
        return None, f"missing required field(s): {', '.join(sorted(missing))}"

    extra = [key for key in parsed if key not in properties]
    if extra:
        return None, f"unexpected field(s): {', '.join(sorted(extra))}"

    return parsed, ""


def build_prompt(
    *,
    instructions: str,
    facts: FactsBundle,
    untrusted: Sequence[UntrustedText] = (),
) -> str:
    """Assemble a prompt from the only two things allowed into one (rule 3).

    Facts first, then the fenced untrusted blocks, then the instructions again
    as the last thing the model reads. Repeating them is not belt and braces for
    its own sake: the untrusted block sits between, and the instruction nearest
    the end is the one a prompt-injected payload has to argue against.
    """
    parts = [instructions, "", "Facts (computed by code, authoritative):", facts.as_lines()]
    if untrusted:
        parts += ["", untrusted_block(list(untrusted))]
    parts += ["", instructions]
    return "\n".join(parts)


async def structured(
    *,
    task: str,
    schema: Mapping[str, Any],
    prompt: str,
    provider: ModelProvider,
    routes: ModelRoutes,
    model_ids: Mapping[Tier, str],
    spent_today_paise: int,
    tools: ToolRegistry | None = None,
    timeout_s: int = 30,
    max_retries: int = 1,
    cap_paise: int | None = None,
    agent_reserve_paise: int | None = None,
    schema_name: str | None = None,
) -> StructuredCall:
    """One structured call. Returns a value or an ``Abstain``, never raises.

    ``spent_today_paise`` is read by the caller from ``ai_costs`` for the UTC
    trading day — passed in rather than queried here, so the budget check sits
    in the caller's transaction alongside the row this call will write.
    """
    route = routes.for_task(task)

    budget_kwargs: dict[str, int] = {}
    if cap_paise is not None:
        budget_kwargs["cap_paise"] = cap_paise
    if agent_reserve_paise is not None:
        budget_kwargs["agent_reserve_paise"] = agent_reserve_paise

    spend = decide(
        spent_today_paise=spent_today_paise,
        requested_tier=route.tier,
        is_agent_task=route.agent_task,
        **budget_kwargs,
    )

    if spend.outcome is SpendOutcome.ABSTAIN:
        # No call is made, so nothing is charged. The row is still written, with
        # outcome `capped`, because "the agent paused because it was out of
        # budget" is a thing the admin screen has to be able to show.
        return StructuredCall(
            value=None,
            abstain=Abstain(
                AbstainReason.COST_CAP,
                detail=f"daily cap spent ({spent_today_paise} paise)",
            ),
            record=CallRecord(
                task=task,
                model=model_ids.get(route.tier, ""),
                tier=route.tier,
                outcome="capped",
                cost_paise=0,
                schema_name=schema_name,
                prompt_version=routes.version,
                attempts=0,
            ),
        )

    tier = spend.tier
    model = model_ids.get(tier)
    if not model:
        # A missing model ID is a configuration error, not a model failure, and
        # it must not look like one on the admin screen.
        return StructuredCall(
            value=None,
            abstain=Abstain(
                AbstainReason.PROVIDER_ERROR,
                detail=f"no model ID configured for the {tier} tier",
            ),
            record=CallRecord(
                task=task,
                model="",
                tier=tier,
                outcome="error",
                cost_paise=0,
                schema_name=schema_name,
                prompt_version=routes.version,
                attempts=0,
            ),
        )

    payload = tools.payload() if tools is not None else []
    # Rule 3, last gate before the request leaves. Raises rather than abstains:
    # a forbidden tool type is our bug, found at the first call, and silently
    # abstaining would hide it.
    assert_no_forbidden_tool_types(payload)

    attempt_prompt = prompt
    total_cost = 0
    last_error = ""
    reply: ModelReply | None = None

    for attempt in range(1, max_retries + 2):
        try:
            reply = await provider.complete(
                model=model,
                prompt=attempt_prompt,
                schema=schema,
                tools=payload,
                timeout_s=timeout_s,
            )
        except ProviderTimeout as error:
            return _failed(
                task,
                model,
                tier,
                schema_name,
                routes.version,
                total_cost,
                attempt,
                AbstainReason.TIMEOUT,
                str(error),
                "error",
            )
        except Exception as error:
            return _failed(
                task,
                model,
                tier,
                schema_name,
                routes.version,
                total_cost,
                attempt,
                AbstainReason.PROVIDER_ERROR,
                f"{type(error).__name__}: {error}",
                "error",
            )

        total_cost += reply.cost_paise
        value, last_error = _validate(reply.text, schema)

        if value is not None:
            return StructuredCall(
                value=value,
                abstain=None,
                record=CallRecord(
                    task=task,
                    model=model,
                    tier=tier,
                    outcome="ok",
                    cost_paise=total_cost,
                    input_tokens=reply.input_tokens,
                    output_tokens=reply.output_tokens,
                    cache_read_tokens=reply.cache_read_tokens,
                    latency_ms=reply.latency_ms,
                    schema_name=schema_name,
                    prompt_version=routes.version,
                    output=value,
                    attempts=attempt,
                ),
            )

        # Spec 01: "One retry with the validation error, then Abstain". The
        # error goes back verbatim because a model told what was wrong usually
        # fixes it, and a model told only "invalid" usually repeats itself.
        attempt_prompt = (
            f"{prompt}\n\nYour previous reply was rejected: {last_error}\n"
            "Reply again with JSON matching the schema exactly, and nothing else."
        )

    return _failed(
        task,
        model,
        tier,
        schema_name,
        routes.version,
        total_cost,
        max_retries + 1,
        AbstainReason.INVALID_OUTPUT,
        last_error,
        "invalid",
    )


def _failed(
    task: str,
    model: str,
    tier: Tier,
    schema_name: str | None,
    prompt_version: str,
    cost_paise: int,
    attempts: int,
    reason: AbstainReason,
    detail: str,
    outcome: str,
) -> StructuredCall:
    """A failure, with its cost still recorded.

    The cost is charged even when the answer is unusable: the tokens were spent,
    and a cap that only counted successful calls could be walked past by
    anything that failed reliably.
    """
    return StructuredCall(
        value=None,
        abstain=Abstain(reason, detail=detail),
        record=CallRecord(
            task=task,
            model=model,
            tier=tier,
            outcome=outcome,
            cost_paise=cost_paise,
            schema_name=schema_name,
            prompt_version=prompt_version,
            attempts=attempts,
        ),
    )
