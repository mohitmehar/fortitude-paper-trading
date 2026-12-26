"""The read-only tool registry. Rule 3's other half.

Rule 3: "The model never places an order. It has no order tool, no shell, no
code execution and no SQL."

A registry rather than a convention, because the failure it prevents is quiet.
A tool handed to a model is a capability that nobody re-reads once the feature
ships, and the gap between "we would never give it an order tool" and "someone
added ``update_card`` because it was convenient" is one pull request.

Three independent checks, because each catches what the others do not:

1. **The name.** Refused if it contains any of
   :data:`~fortitude_core.model_gateway.types.FORBIDDEN_TOOL_WORDS`.
2. **The declared effect.** A tool must say it is read-only. A tool that writes
   is refused whatever it is called, which is what catches a well-named
   mutation like ``persist_preference``.
3. **The type.** No code-execution, shell or computer-use tool type is ever
   sent, which is a rule about the *provider's* vocabulary rather than ours —
   so it is checked where the payload is built, not where the tool is defined.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final

from fortitude_core.model_gateway.types import FORBIDDEN_TOOL_WORDS

__all__ = [
    "FORBIDDEN_TOOL_TYPES",
    "ReadOnlyTool",
    "ToolRefused",
    "ToolRegistry",
]


class ToolRefused(ValueError):
    """A tool was rejected at registration. Raised, not returned.

    The one place in the gateway where raising is right: this happens at
    start-up, from code the team wrote, and a registry that silently dropped an
    unsafe tool would leave the author thinking it was there.
    """


# Provider tool *types* that must never appear in a request. These are the
# hosted APIs' own names for a sandbox, a shell and a desktop.
FORBIDDEN_TOOL_TYPES: Final[frozenset[str]] = frozenset(
    {
        "code_execution",
        "code_interpreter",
        "bash",
        "shell",
        "computer",
        "computer_use",
        "text_editor",
        "str_replace_editor",
        "file_write",
        "web_search",
    }
)
"""``web_search`` is on the list too: rule 3 says links are fetched only by our
server through ``safe_fetch``, so a provider-side fetch would route around both
the allow-list and the audit row."""


@dataclass(frozen=True, slots=True)
class ReadOnlyTool:
    """A tool the model may call. It reads; it cannot change anything.

    ``read_only`` has no default. A default of ``True`` would make the safe
    answer the one you get by not thinking about it, and this is the field that
    decides whether rule 3 holds.
    """

    name: str
    description: str
    schema: Mapping[str, Any]
    handler: Callable[..., Awaitable[Any]]
    read_only: bool

    def as_payload(self) -> dict[str, Any]:
        """The provider-shaped definition. No ``type``, so no tool type is sent.

        A plain function tool is the only kind this gateway can express, which
        is how "no code-execution tool type is ever sent" becomes a property of
        the code rather than a promise.
        """
        return {
            "name": self.name,
            "description": self.description,
            "input_schema": dict(self.schema),
        }


class ToolRegistry:
    """Every tool the gateway may offer, checked on the way in."""

    def __init__(self) -> None:
        self._tools: dict[str, ReadOnlyTool] = {}

    def register(self, tool: ReadOnlyTool) -> ReadOnlyTool:
        """Add a tool, or refuse it and say why."""
        if not tool.read_only:
            raise ToolRefused(
                f"{tool.name!r} declares itself not read-only. The model proposes; "
                "code decides (rule 3). A tool that changes anything belongs behind "
                "the card builder, not in a prompt."
            )

        lowered = tool.name.lower()
        for word in FORBIDDEN_TOOL_WORDS:
            if word in lowered:
                raise ToolRefused(
                    f"{tool.name!r} contains {word!r}, which is on the forbidden list "
                    "(spec 01). Rename it if it is genuinely a read, or move it out of "
                    "the registry if it is not."
                )

        if tool.name in self._tools:
            raise ToolRefused(f"{tool.name!r} is already registered")

        self._tools[tool.name] = tool
        return tool

    def get(self, name: str) -> ReadOnlyTool | None:
        return self._tools.get(name)

    def names(self) -> tuple[str, ...]:
        return tuple(sorted(self._tools))

    def payload(self) -> list[dict[str, Any]]:
        """Every tool, provider-shaped, ready to send."""
        return [self._tools[name].as_payload() for name in sorted(self._tools)]

    def __len__(self) -> int:
        return len(self._tools)


def assert_no_forbidden_tool_types(payload: Sequence[Mapping[str, Any]]) -> None:
    """Last check before a request leaves. Spec 01's "recording provider" test.

    Called on the built payload rather than on the registry, because a tool type
    can only be introduced by whatever assembles the request — and that is the
    code a future feature would change.
    """
    for tool in payload:
        declared = tool.get("type")
        if declared is None:
            continue
        if str(declared).lower() in FORBIDDEN_TOOL_TYPES:
            raise ToolRefused(
                f"tool type {declared!r} would give the model a sandbox, a shell or a "
                "desktop. Rule 3: it has none of those, ever."
            )
