"""The only way our code talks to a model.

Structured outputs only, a read-only tool registry, a per-user daily cost cap,
and ``Abstain`` rather than a guess when anything fails.

The three things rule 3 needs this package to enforce:

1. **No shell, no code execution, no SQL, no order tool.** ``tools.py`` refuses
   a tool whose name contains any forbidden word, refuses one that does not
   declare itself read-only, and can only express a plain function tool — so no
   provider tool *type* is ever sent. A final check on the built payload is the
   last gate before a request leaves.
2. **Nothing the model wrote is fed back.** ``ai_calls.output`` is audit only,
   and ``.importlinter``'s ``prompts-no-model-output`` contract stops a prompt
   builder importing the repository that reads it.
3. **Every number comes from code.** A prompt carries a ``FactsBundle`` of
   code-computed strings and ``UntrustedText`` fenced as data. Nothing else.

**What is not here.** The Anthropic SDK provider, and any real model call. The
day-3 model test has not run (spec 01's last feature, OPEN-QUESTIONS Q6): it
picks a model per task by measuring candidates, it costs real money, and the
choice is the owner's. There is no API key in this environment either. So
``gateway.py`` defines a one-method ``ModelProvider`` protocol and a
``RecordingProvider`` that answers from a script, and the machinery around the
call is fully tested without one.

``routes.json`` maps a task to a *tier*, not to a model ID. The IDs are config
(``ANTHROPIC_MODEL_LARGE``, ``ANTHROPIC_MODEL_SMALL``), because the two change
for different reasons: an ID moves when a provider deprecates one, a tier moves
when the day-3 test says the cheaper model is good enough.
"""

from fortitude_core.model_gateway.gateway import (
    CallRecord,
    ModelProvider,
    ModelReply,
    ProviderTimeout,
    RecordingProvider,
    StructuredCall,
    build_prompt,
    structured,
)
from fortitude_core.model_gateway.routes import ModelRoutes, RouteError, TaskRoute
from fortitude_core.model_gateway.spend import (
    AGENT_DAILY_RESERVE_PAISE,
    DAILY_CAP_PAISE,
    WEEKLY_TARGET_PAISE,
    SpendDecision,
    SpendOutcome,
    decide,
    over_weekly_target,
    week_of,
)
from fortitude_core.model_gateway.tools import (
    FORBIDDEN_TOOL_TYPES,
    ReadOnlyTool,
    ToolRefused,
    ToolRegistry,
    assert_no_forbidden_tool_types,
)
from fortitude_core.model_gateway.types import (
    FORBIDDEN_TOOL_WORDS,
    Abstain,
    AbstainReason,
    FactsBundle,
    Tier,
    UntrustedText,
)

__all__ = [
    "AGENT_DAILY_RESERVE_PAISE",
    "DAILY_CAP_PAISE",
    "FORBIDDEN_TOOL_TYPES",
    "FORBIDDEN_TOOL_WORDS",
    "WEEKLY_TARGET_PAISE",
    "Abstain",
    "AbstainReason",
    "CallRecord",
    "FactsBundle",
    "ModelProvider",
    "ModelReply",
    "ModelRoutes",
    "ProviderTimeout",
    "ReadOnlyTool",
    "RecordingProvider",
    "RouteError",
    "SpendDecision",
    "SpendOutcome",
    "StructuredCall",
    "TaskRoute",
    "Tier",
    "ToolRefused",
    "ToolRegistry",
    "UntrustedText",
    "assert_no_forbidden_tool_types",
    "build_prompt",
    "decide",
    "over_weekly_target",
    "structured",
    "week_of",
]
