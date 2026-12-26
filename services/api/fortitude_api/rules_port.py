"""The seam to Module 8's composer.

Reading a plain-words rule is a model call (structured output, no tools, daily
cost cap), and the api holds no model key. The api talks to this Protocol; until
the composer is wired in ``build_real_ctx`` the default says plainly that rule
writing is unavailable, the same arrangement as ``UnavailableSms``.

The port returns a ``Draft`` built and validated by code. The model's words never
reach a response except the one-line case label (rule 3).
"""

from __future__ import annotations

from typing import Protocol
from uuid import UUID

from fortitude_api import copy
from fortitude_rules.draft import Draft

__all__ = ["RulesPort", "UnavailableRules"]


class RulesPort(Protocol):
    async def read(self, user_id: UUID, text: str, instrument: str | None) -> Draft: ...


class UnavailableRules:
    async def read(self, user_id: UUID, text: str, instrument: str | None) -> Draft:
        from fortitude_api.context import ServiceError  # context imports this module

        raise ServiceError(503, copy.RULES_UNAVAILABLE, code="rules_unavailable")
