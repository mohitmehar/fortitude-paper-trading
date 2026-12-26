"""Plain records shared by the pg conftest and tests (a conftest cannot be imported)."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Urls:
    agent: str
    system: str
    migrator: str


@dataclass(frozen=True)
class Trader:
    user_id: str
    other_user_id: str
    agent_id: str
    stopped_agent_id: str
    mandate_id: str
    symbol: str
    event_id: str
