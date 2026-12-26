"""Alembic environment. SQL-first, so there is no model metadata to compare.

Two things this file is responsible for:

- **The role.** Migrations connect as ``fortitude_migrator``, which owns every
  object and is never used at run time. Reading the URL from
  ``DATABASE_URL_MIGRATOR`` rather than ``alembic.ini`` means there is no way
  to point a migration at a runtime role by editing a config file.
- **No autogenerate.** ``target_metadata`` stays ``None``. Policies, triggers,
  grants and CHECK constraints are the substance of this schema and an
  ORM-diff tool models none of them, so every revision is explicit SQL
  (handover 5.4).
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

from alembic import context
from sqlalchemy import engine_from_config, pool

# `alembic -c db/alembic.ini` does not put the repo root on sys.path, and the
# revisions import the shared SQL loader from this package.
_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from fortitude_core.config import dotenv_into_environ  # noqa: E402

_URL_VAR = "DATABASE_URL_MIGRATOR"


def _url() -> str:
    dotenv_into_environ(_REPO_ROOT / ".env")

    # CI and the database tests hand over one superuser-ish URL rather than six
    # role URLs, because the migrator role is created by db/init/00_roles.sql
    # and the test harness owns the database it is given.
    url = os.environ.get(_URL_VAR) or os.environ.get("TEST_DATABASE_URL", "")
    if not url:
        raise SystemExit(
            f"alembic: {_URL_VAR} is not set. Copy .env.example to .env, or set "
            f"TEST_DATABASE_URL when running against a throwaway database."
        )
    return url


def run_migrations_offline() -> None:
    """Emit SQL to stdout instead of connecting. Used for review, not deploys."""
    context.configure(
        url=_url(),
        target_metadata=None,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    config = context.config
    section = config.get_section(config.config_ini_section, {})
    section["sqlalchemy.url"] = _url()

    connectable = engine_from_config(section, prefix="sqlalchemy.", poolclass=pool.NullPool)
    with connectable.connect() as connection:
        context.configure(connection=connection, target_metadata=None)
        with context.begin_transaction():
            context.run_migrations()
    connectable.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
