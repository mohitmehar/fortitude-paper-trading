"""Load and run a revision's SQL file.

Every revision in ``db/migrations/versions/`` is three lines of Python around a
call to :func:`run_sql`. The substance lives in ``db/migrations/sql/*.sql``,
because that is what a reviewer needs to read: RLS policies, triggers, grants
and CHECK constraints are SQL, and wrapping them in Python strings only makes
them harder to see (handover 5.4).

The SQL goes to the driver cursor rather than through
:meth:`~sqlalchemy.engine.Connection.exec_driver_sql`, for two reasons that
both bite in this schema:

- **Percent signs.** psycopg's paramstyle is ``pyformat``, so a statement
  handed parameters has its ``%`` treated as a placeholder. The inherited
  baseline contains ``24 % funding_interval_hours = 0``. Passing the string to
  the cursor with no parameters at all means no interpolation happens.
- **Several statements at once.** A revision is one file of many statements,
  including ``$$ … $$`` function bodies with semicolons inside them. psycopg
  sends the whole string to the server, which parses it properly; nothing here
  has to split SQL on semicolons, which is a thing no regular expression does
  correctly.

It is still one transaction per revision — ``transaction_per_migration`` in
``alembic.ini`` — because the cursor belongs to the connection Alembic already
opened and began.
"""

from __future__ import annotations

from pathlib import Path

from alembic import op

SQL_DIR = Path(__file__).resolve().parent / "sql"


def sql_text(name: str) -> str:
    """Return the text of ``db/migrations/sql/<name>``.

    Raises ``FileNotFoundError`` rather than running nothing, so a typo in a
    revision fails the migration instead of silently applying an empty one.
    """
    path = SQL_DIR / name
    if not path.is_file():
        raise FileNotFoundError(f"migration SQL not found: {path}")
    return path.read_text(encoding="utf-8")


def run_sql(name: str) -> None:
    """Execute every statement in ``db/migrations/sql/<name>``."""
    statements = sql_text(name)
    bind = op.get_bind()
    raw = bind.connection.dbapi_connection
    if raw is None:  # pragma: no cover - only on a closed connection
        raise RuntimeError("no DBAPI connection behind the Alembic bind")
    # Not `with raw.cursor() as cursor`: psycopg's cursor is a context manager,
    # but SQLAlchemy types this as the DBAPI `Cursor` protocol, which does not
    # declare __enter__ / __exit__ — so `with` is a mypy error on a line that
    # would work fine. close() in a finally says the same thing.
    cursor = raw.cursor()
    try:
        cursor.execute(statements)
    finally:
        cursor.close()
