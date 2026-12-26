"""The two transactions the trade service asks for, with the roles behind them.

``reader`` is ``fortitude_app`` scoped to the signed-in trader, so row-level
security does the scoping. ``writer`` is ``fortitude_system``: the engine's
journal writes ``paper_ledger``, ``risk_checks`` and heartbeats, which the app
role has no grant on. System sees every user's rows, so the service takes the
user id from the session and puts it in every statement; a test pins that one
trader cannot place another's card.
"""

from __future__ import annotations

from contextlib import AbstractAsyncContextManager
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from fortitude_core.db import as_trade_writer, as_user

__all__ = ["PgTradeDb"]


class PgTradeDb:
    def __init__(self, app_engine: AsyncEngine, system_engine: AsyncEngine | None) -> None:
        self._app = app_engine
        self._system = system_engine

    def reader(self, user_id: UUID) -> AbstractAsyncContextManager[AsyncConnection]:
        return as_user(self._app, user_id)

    def writer(self) -> AbstractAsyncContextManager[AsyncConnection]:
        if self._system is None:
            raise RuntimeError("DATABASE_URL_SYSTEM is not set; trades cannot be placed")
        return as_trade_writer(self._system)
