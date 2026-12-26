"""Bootstrap the first admin.

    DATABASE_URL_MIGRATOR=... python -m fortitude_api.cli create-admin \\
        --email founder@example.com --name "Founder"

Nobody can approve the first request until one admin exists, and no runtime
role may create users. So the owner runs this once, by hand, with the migrator
URL. The migrator owns every table but FORCE ROW LEVEL SECURITY applies to it
too, so the statement runs ``SET LOCAL ROLE fortitude_system`` first - the same
way the seed migration does (``db/init/00_roles.sql`` grants the membership).

It prints no code and sets no password. The admin then signs in at /sign-in
with a one-time code sent to that email, like everyone else, so SMTP has to be
configured first. Running it again for an existing email promotes that user and
re-activates them; it never creates a duplicate.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys

from sqlalchemy import text

from fortitude_api.security import normalise_email
from fortitude_core.audit import Actor, Subject, write_audit
from fortitude_core.config import read_dotenv
from fortitude_core.db import get_engine, use_selector_event_loop

__all__ = ["main"]


async def create_admin(url: str, email: str, name: str) -> str:
    engine = get_engine(url)
    async with engine.begin() as conn:
        await conn.execute(text("set local role fortitude_system"))
        row = (
            await conn.execute(
                text(
                    """
                    insert into users (display_name, email, role, status)
                    values (:n, cast(:e as citext), 'admin', 'active')
                    on conflict (email) do update set role = 'admin', status = 'active'
                    returning id
                    """
                ),
                {"n": name, "e": email},
            )
        ).one()
        await write_audit(
            conn,
            user_id=row.id,
            actor=Actor("system", "cli.create-admin"),
            action="admin.approve",
            subject=Subject("user", str(row.id)),
            inputs={"bootstrap": True, "user_id": str(row.id)},
            payload={"bootstrap": True, "user_id": str(row.id)},
        )
    await engine.dispose()
    return str(row.id)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="fortitude_api.cli")
    sub = parser.add_subparsers(dest="command", required=True)
    admin = sub.add_parser("create-admin", help="create or promote the first admin")
    admin.add_argument("--email", default=None, help="defaults to BOOTSTRAP_ADMIN_EMAIL")
    admin.add_argument("--name", default="Founder")
    args = parser.parse_args(argv)

    env = {**read_dotenv(".env"), **os.environ}
    url = env.get("DATABASE_URL_MIGRATOR", "").strip()
    raw_email = args.email or env.get("BOOTSTRAP_ADMIN_EMAIL", "")
    email = normalise_email(raw_email)
    if not url:
        print("DATABASE_URL_MIGRATOR is not set.", file=sys.stderr)  # noqa: T201
        return 2
    if email is None:
        print("Give a valid --email, or set BOOTSTRAP_ADMIN_EMAIL.", file=sys.stderr)  # noqa: T201
        return 2

    use_selector_event_loop()
    user_id = asyncio.run(create_admin(url, email, args.name))
    print(f"Admin ready: {user_id}. Sign in at /sign-in with a code sent to that email.")  # noqa: T201
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
