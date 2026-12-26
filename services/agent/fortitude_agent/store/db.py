"""One short transaction per call, scoped to a user when there is one.

``app.user_id`` is set with ``set_config(..., is_local => true)``, so it is
undone at commit or rollback and a connection never carries one user's scope to
the next (the same reason ``fortitude_core.db.as_user`` does it this way). The
database role is whatever the connection string says; for the service it is
``fortitude_agent``, and for the tests it is too.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any, LiteralString

import psycopg
from psycopg.rows import DictRow, dict_row

Conn = psycopg.Connection[DictRow]


def conninfo_from_url(url: str) -> str:
    """``postgresql+psycopg://`` is SQLAlchemy's spelling; libpq wants ``postgresql://``."""
    return url.replace("postgresql+psycopg://", "postgresql://", 1)


class AgentDb:
    def __init__(self, url: str) -> None:
        self._conninfo = conninfo_from_url(url)

    @contextmanager
    def tx(self, user_id: str | None = None) -> Iterator[Conn]:
        """A transaction as the connecting role, scoped to ``user_id`` if given."""
        with psycopg.connect(self._conninfo, row_factory=dict_row) as conn, conn.transaction():
            if user_id is not None:
                conn.execute("select set_config('app.user_id', %s, true)", (user_id,))
            yield conn

    # ``LiteralString``: mypy refuses a statement assembled at run time, which is
    # the "fixed SQL only" rule enforced by the type checker.
    def one(
        self, sql: LiteralString, params: tuple[Any, ...] = (), user_id: str | None = None
    ) -> dict[str, Any] | None:
        with self.tx(user_id) as conn:
            return conn.execute(sql, params).fetchone()

    def all(
        self, sql: LiteralString, params: tuple[Any, ...] = (), user_id: str | None = None
    ) -> list[dict[str, Any]]:
        with self.tx(user_id) as conn:
            return list(conn.execute(sql, params).fetchall())
