"""The model gateway as this service uses it.

``structured(...)`` returns a validated object or an ``Abstain``; it never
returns text. What it enforces, in order:

1. no key -> ``Abstain("not_configured")``, no call;
2. cost admission (cost.py): past the daily cap an agent task abstains with
   ``cost_cap`` and raises an alert; other tasks fall back to the small model;
3. the model may only call read-only tools from the registry, re-checked here
   against ``READ_ONLY_TOOL_NAMES``; tool output that reads like an instruction
   is withheld;
4. the reply must be one ``submit`` call that validates against the schema; one
   that does not is recorded as ``invalid`` and **not shown**;
5. every call is recorded (``ai_calls``) and its cost added to ``ai_costs``.

**What is shared and what is not.** The shared gateway
(``fortitude_core.model_gateway``) owns the spend policy (D4's cap, the agent's
reserve, the downgrade) and the last-gate refusal of provider tool types; this
module calls both, through ``cost.admit`` and ``assert_no_forbidden_tool_types``,
and no longer carries a copy of either (docs/RECONCILE.md item 4). What stays
here is the part the shared one does not do: a bounded loop of read-only tool
calls that ends in one ``submit`` call, over this service's own transport. The
shared ``structured()`` is a single-shot call behind a one-method provider
protocol and has no tool loop, so wrapping it would mean growing it, and the tool
loop is exactly the part rule 3 wants kept small and local.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ValidationError

from fortitude_agent.config import AgentConfig
from fortitude_agent.cost import TaskClass, Tier, admit, check_weekly, cost_usd, usd_to_paise
from fortitude_agent.domain import UntrustedItem
from fortitude_agent.ports import AlertSink, CallRecord, CallRecorder, CostLedger
from fortitude_agent.prompts import BuiltPrompt
from fortitude_agent.screen import screen
from fortitude_agent.tools import READ_ONLY_TOOL_NAMES, ToolRegistry
from fortitude_agent.transport import ModelRequest, ModelResponse, Transport, TransportError
from fortitude_core.model_gateway import AbstainReason, assert_no_forbidden_tool_types
from fortitude_core.timeutil import trading_day

SUBMIT: str = "submit"

#: What replaces a forced `tool_choice`, which these models refuse with a 400.
#: It is a weaker instrument than the API-level force was, and deliberately so:
#: the schema check is what actually decides whether a reply is shown, and a
#: model that ignores this produces a reply with no `submit` call, which the
#: caller already treats as nothing to do.
MUST_SUBMIT: str = (
    "\n\nThis is your last round. Call the `submit` tool with your answer. "
    "Do not reply with prose: an answer that is not a `submit` call is discarded."
)


@dataclass(frozen=True, slots=True)
class Abstain:
    reason: (
        str  # not_configured | cost_cap | schema_invalid | model_error | unknown_tool | no_answer
    )
    detail: str = ""


@dataclass(frozen=True, slots=True)
class Reply[T: BaseModel]:
    value: T | None
    abstain: Abstain | None
    ai_call_id: str | None = None


class Gateway:
    def __init__(
        self,
        cfg: AgentConfig,
        transport: Transport | None,
        recorder: CallRecorder,
        ledger: CostLedger,
        alerts: AlertSink,
    ) -> None:
        self._cfg = cfg
        self._transport = transport
        self._recorder = recorder
        self._ledger = ledger
        self._alerts = alerts

    # -----------------------------------------------------------------
    def _model_for(self, tier: Tier) -> str:
        return self._cfg.model_large if tier == "large" else self._cfg.model_small

    def _record(
        self,
        *,
        user_id: str,
        task: str,
        built: BuiltPrompt,
        tier: Tier,
        schema: type[BaseModel],
        digest: bytes,
        usage: tuple[int, int, int],
        outcome: str,
        started: float,
        output: dict[str, Any] | None,
        day_now: datetime,
    ) -> str:
        usd = cost_usd(tier, usage[0], usage[1], usage[2], self._cfg)
        paise = usd_to_paise(usd, self._cfg) if usage[0] or usage[1] else 0
        call_id = self._recorder.record(
            CallRecord(
                user_id=user_id,
                task=task,
                prompt_version=built.version,
                model=self._model_for(tier),
                tier=tier,
                input_tokens=usage[0],
                output_tokens=usage[1],
                cache_read_tokens=usage[2],
                cost_usd=usd,
                cost_paise=paise,
                latency_ms=int((time.monotonic() - started) * 1000),
                outcome=outcome,  # type: ignore[arg-type]
                schema_name=schema.__name__,
                request_digest=digest,
                output=output,
            )
        )
        if paise:
            day = trading_day(day_now)
            self._ledger.add(user_id, day, paise)
            check_weekly(user_id, day, self._ledger, self._alerts, self._cfg)
        return call_id

    # -----------------------------------------------------------------
    async def structured[T: BaseModel](
        self,
        *,
        user_id: str,
        task: str,
        task_class: TaskClass,
        schema: type[T],
        built: BuiltPrompt,
        tier: Tier,
        now: datetime,
        tools: ToolRegistry | None = None,
    ) -> Reply[T]:
        started = time.monotonic()
        digest = hashlib.sha256((built.system + "\x00" + built.user).encode()).digest()
        if self._transport is None or not self._cfg.gateway_ready:
            return Reply(None, Abstain("not_configured", "no ANTHROPIC_API_KEY"))

        day = trading_day(now)
        admission = admit(
            task_class,
            tier,
            self._ledger.spent_on(user_id, day),
            self._cfg,
            len(built.system) + len(built.user),
        )
        if not admission.allowed:
            if task_class == "agent":  # D4: past the cap the agent abstains and pauses
                self._alerts.notify(
                    "agent_cost_cap",
                    user_id,
                    f"cap:{user_id}:{day.isoformat()}",
                    "The agent is paused for today.",
                )
            call_id = self._record(
                user_id=user_id,
                task=task,
                built=built,
                tier=admission.tier,
                schema=schema,
                digest=digest,
                usage=(0, 0, 0),
                outcome="capped",
                started=started,
                output=None,
                day_now=now,
            )
            return Reply(None, Abstain(AbstainReason.COST_CAP.value), call_id)
        tier = admission.tier

        submit_tool = {
            "name": SUBMIT,
            "description": "Return your answer. This is the only way to answer.",
            "input_schema": schema.model_json_schema(),
        }
        tool_specs = (tools.specs() if tools else []) + [submit_tool]
        # Rule 3, a gate the registry does not know about: the shared one that
        # refuses a provider tool type (shell, code execution, computer use).
        assert_no_forbidden_tool_types(tool_specs)
        messages: list[dict[str, Any]] = [{"role": "user", "content": built.user}]
        usage = [0, 0, 0]
        result: Reply[T] | None = None
        raw_output: dict[str, Any] | None = None
        outcome = "ok"

        try:
            only_round = tools is None or self._cfg.max_tool_rounds == 0
            for round_no in range(self._cfg.max_tool_rounds + 1):
                last_round = round_no == self._cfg.max_tool_rounds
                # The system prompt is fixed for the whole run. A reply's thinking
                # blocks are valid only against the exact prefix that produced
                # them, so changing `system` on a later round is a 400.
                if last_round and round_no > 0:
                    messages[-1]["content"].append({"type": "text", "text": MUST_SUBMIT.strip()})
                request = ModelRequest(
                    model=self._model_for(tier),
                    system=built.system + (MUST_SUBMIT if only_round else ""),
                    messages=messages,
                    tools=tool_specs,
                    # `auto`, never `any` or `{"type": "tool"}`: forced tool use
                    # returns a 400 on these models. What actually guarantees a
                    # usable reply is rule 4 - a reply failing its schema is
                    # never shown - not the API forcing a call, so the guarantee
                    # is unchanged. Where a call used to be forced we now say so
                    # in the prompt.
                    tool_choice={"type": "auto"},
                    max_tokens=self._cfg.max_output_tokens,
                )
                response = await asyncio.wait_for(
                    self._transport.send(request), timeout=self._cfg.timeout_seconds
                )
                usage[0] += response.input_tokens
                usage[1] += response.output_tokens
                usage[2] += response.cache_read_tokens

                calls = [b for b in response.blocks if b.get("type") == "tool_use"]
                submit = next((c for c in calls if c.get("name") == SUBMIT), None)
                if submit is not None:
                    raw = submit.get("input")
                    raw_output = raw if isinstance(raw, dict) else None
                    try:
                        value = schema.model_validate(raw)
                    except ValidationError as error:
                        outcome = "invalid"
                        result = Reply(None, Abstain("schema_invalid", _short(error)))
                    else:
                        result = Reply(value, None)
                    break

                if not calls:
                    outcome = "abstain"
                    result = Reply(None, Abstain("no_answer"))
                    break

                results = self._run_tools(calls, tools)
                if results is None:
                    outcome = "abstain"
                    result = Reply(None, Abstain("unknown_tool"))
                    break
                messages.append({"role": "assistant", "content": response.blocks})
                messages.append({"role": "user", "content": results})
        except (TransportError, TimeoutError) as error:
            outcome = "error"
            result = Reply(None, Abstain("model_error", type(error).__name__))

        if result is None:
            outcome = "abstain"
            result = Reply(None, Abstain("no_answer"))

        call_id = self._record(
            user_id=user_id,
            task=task,
            built=built,
            tier=tier,
            schema=schema,
            digest=digest,
            usage=(usage[0], usage[1], usage[2]),
            outcome=outcome,
            started=started,
            output=raw_output,
            day_now=now,
        )
        return Reply(result.value, result.abstain, call_id)

    # -----------------------------------------------------------------
    @staticmethod
    def _run_tools(
        calls: list[dict[str, Any]], tools: ToolRegistry | None
    ) -> list[dict[str, Any]] | None:
        """Run read-only tool calls. ``None`` means the model asked for something it may not."""
        out: list[dict[str, Any]] = []
        for call in calls:
            name = str(call.get("name"))
            tool = tools.get(name) if tools is not None else None
            # Checked here as well as in the registry: two independent gates.
            if tool is None or name not in READ_ONLY_TOOL_NAMES:
                return None
            args = call.get("input")
            if not isinstance(args, dict):
                return None
            try:
                data = tool.run(args)
            except (KeyError, TypeError, ValueError):
                content = "error: bad arguments"
            else:
                text = json.dumps(data, default=str, ensure_ascii=True)
                flagged = screen([UntrustedItem(kind="tool result", text=text)]).flagged
                content = "withheld: text that reads like an instruction" if flagged else text
            out.append({"type": "tool_result", "tool_use_id": call.get("id"), "content": content})
        return out


def _short(error: ValidationError) -> str:
    return "; ".join(f"{'.'.join(map(str, e['loc']))}: {e['type']}" for e in error.errors()[:5])


__all__ = ["SUBMIT", "Abstain", "Gateway", "ModelResponse", "Reply"]
