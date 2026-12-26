"""The migrations apply, roll back and apply again.

This is the test that replaced a SQL parser. ``docs/adr/0003-pglast-licence.md``
has the history: the plan was to parse every revision and assert things about
the statements, the parser that could do it is GPL-3.0 and R17 forbids it, and
asking a real Postgres 17 to run the sequence is stronger anyway — it proves
the SQL is valid, the order is right and the downgrades work, none of which a
parser would have told us.

``upgrade head → downgrade base → upgrade head`` is what CI runs. A downgrade
that half-works is worse than none, because it is discovered during an incident.
"""

from __future__ import annotations

import os
from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import Engine, text

from db.tests.conftest import (
    REPO_ROOT,
    SEED_ROLE,
    public_tables,
    throwaway_database_was_named,
)

pytestmark = pytest.mark.db

SQL_DIR = REPO_ROOT / "db" / "migrations" / "sql"


def _config(engine: Engine) -> Config:
    """An Alembic config pointed at the engine the fixtures built the schema with.

    The URL comes from ``engine`` and not from ``database_url``, which matters
    more than it looks. These tests downgrade and re-upgrade, so they *recreate
    every table*, and whoever is connected becomes the owner. CI hands over a
    superuser URL; using it here would re-own all 55 tables as ``postgres``
    half way through the session, and the append-only tests — which run before
    this file, alphabetically — would pass or fail depending on the order they
    happened to be collected in.
    """
    os.environ["DATABASE_URL_MIGRATOR"] = engine.url.render_as_string(hide_password=False)
    return Config(str(REPO_ROOT / "db" / "alembic.ini"))


def test_revisions_are_a_single_unbranched_line() -> None:
    """One line of history. A branch means two revisions claim the same parent
    and `upgrade head` becomes ambiguous."""
    script = ScriptDirectory.from_config(Config(str(REPO_ROOT / "db" / "alembic.ini")))
    heads = script.get_heads()
    assert len(heads) == 1, f"expected one head, found {heads}"

    revisions = list(script.walk_revisions())
    ids = [r.revision for r in revisions]
    assert len(set(ids)) == len(ids), f"duplicate revision ids: {ids}"
    assert sorted(ids) == sorted(ids, key=str), "revision ids should sort in order"


def test_every_revision_has_its_sql(owner_conn: object) -> None:
    """Each revision is a call to `run_sql`. A missing file would raise during
    the migration, but failing here names it without touching the database."""
    script = ScriptDirectory.from_config(Config(str(REPO_ROOT / "db" / "alembic.ini")))
    missing: list[str] = []
    for revision in script.walk_revisions():
        source = Path(revision.path).read_text(encoding="utf-8")
        for line in source.splitlines():
            stripped = line.strip()
            if stripped.startswith("run_sql("):
                name = stripped[len("run_sql(") :].strip(" )\"'")
                if not (SQL_DIR / name).is_file():
                    missing.append(f"{revision.revision} -> {name}")
    assert missing == [], f"revisions pointing at SQL that is not there: {missing}"


def _refuse_without_a_throwaway_database() -> None:
    """Guard the two tests that drop every table. See conftest for the why."""
    if not throwaway_database_was_named():
        pytest.skip(
            "this test runs `alembic downgrade base`, which drops every table "
            "the migrations made. Point TEST_DATABASE_URL at a database you are "
            "willing to lose and set TEST_DATABASE_IS_THROWAWAY=1 to say so; "
            "the URL alone is not enough, because every pg suite reads it and "
            "it is routinely pointed at the real database. Without the flag "
            "this would run against whatever that URL names and destroy it."
        )


def test_up_down_up(migrated: Engine) -> None:
    """The sequence CI runs. Leaves the database at head, as the other tests
    in this suite expect.

    **It asserts about the tables the chain created, not about the catalogue
    being bare** (RECONCILE item 1d). ``downgrade base`` leaving *nothing* in
    ``public`` is a claim about everything that has ever touched this database,
    and the api suite once applied a schema-request file itself and left two
    tables behind permanently (see ``services/api/tests/pg/conftest.py``). That
    made this test fail for something that is not its business, in CI, where a
    red run is the signal everyone trusts. What the migrations owe us is that
    *their own* tables are gone.
    """
    _refuse_without_a_throwaway_database()
    config = _config(migrated)

    with migrated.connect() as conn:
        at_head = set(public_tables(conn))
    assert at_head, "nothing was created by `upgrade head`"

    command.downgrade(config, "base")
    with migrated.connect() as conn:
        survived = at_head & set(public_tables(conn))
    assert survived == set(), f"`downgrade base` left its own tables behind: {sorted(survived)}"

    command.upgrade(config, "head")
    with migrated.connect() as conn:
        again = set(public_tables(conn))
    assert at_head - again == set(), (
        f"re-applying the migrations did not restore: {sorted(at_head - again)}"
    )
    assert again - at_head == set(), (
        f"re-applying the migrations created tables head did not have: {sorted(again - at_head)}"
    )


def test_up_down_up_does_not_mind_rows_another_suite_committed(migrated: Engine) -> None:
    """The failure RECONCILE item 1d is really about, as a test.

    ``pytest-randomly`` can schedule the migration suite after the api suite,
    which commits. Twice during this build that cost real effort proving the
    failure was environmental, and item 1a names the mechanism: ``0012``
    widened three identifier columns to text because a Fortitude actor is not
    always a person - ``cli.create-admin``, ``engine``,
    ``Resource("export", "fills")`` - and its downgrade narrowed them back
    with a plain cast, which works only on a database where every value
    happens to be a uuid.

    So this commits exactly those rows and then runs the sequence. It cleans up
    after itself for free: ``downgrade base`` drops the tables, which is the
    only way to remove an ``audit_events`` row at all (rule 6 leaves no DELETE
    to anyone).
    """
    _refuse_without_a_throwaway_database()
    config = _config(migrated)

    with migrated.connect() as conn:
        # `set local role`, not `set role`. A plain SET ROLE is session state and
        # survives the commit below, so the connection would go back to the pool
        # acting as fortitude_system - and the next test to need DDL gets
        # "permission denied for schema public" from somewhere it did not come
        # from. SET LOCAL is undone by the commit, which is exactly late enough.
        conn.execute(text(f"set local role {SEED_ROLE}"))
        user_id = conn.execute(
            text(
                "insert into users (email, display_name, role, status) "
                "values (:email, 'Migration fixture', 'user', 'active') returning id"
            ),
            {"email": f"{uuid4()}@fortitude.test"},
        ).scalar_one()
        # A system actor, which is the whole reason 0012 widened the column.
        conn.execute(
            text(
                "insert into audit_events "
                "  (user_id, actor_kind, actor_id, action, subject_kind, subject_id, inputs) "
                "values (:u, 'system', 'engine', 'risk.checked', 'trade_card', :s, '{}'::jsonb)"
            ),
            {"u": user_id, "s": str(uuid4())},
        )
        # And a resource that names a kind of thing rather than a row.
        conn.execute(
            text(
                "insert into access_log "
                "  (user_id, accessor_kind, accessor_id, resource_kind, resource_id, purpose) "
                "values (:u, 'system', 'engine', 'export', 'fills', 'migration fixture')"
            ),
            {"u": user_id},
        )
        conn.commit()

    with migrated.connect() as conn:
        at_head = set(public_tables(conn))

    command.downgrade(config, "base")
    command.upgrade(config, "head")

    with migrated.connect() as conn:
        assert set(public_tables(conn)) == at_head
        # And the rows went with the tables, so the next test starts clean.
        # This transaction is never committed, so SET LOCAL is undone with it.
        conn.execute(text(f"set local role {SEED_ROLE}"))
        assert conn.execute(text("select count(*) from audit_events")).scalar() == 0


def test_one_step_down_and_back(migrated: Engine) -> None:
    """`downgrade -1` on its own, because that is the command a bad deploy
    runs and the last revision is the one most likely to be new.

    Like ``test_up_down_up``, the assertions are about the chain's own tables
    (RECONCILE item 1d): a step down may only *remove* tables, and the step
    back up has to restore exactly what it removed. A table some other suite
    left in ``public`` sits in all three snapshots and is nobody's business
    here.
    """
    _refuse_without_a_throwaway_database()
    config = _config(migrated)

    with migrated.connect() as conn:
        before = set(public_tables(conn))

    command.downgrade(config, "-1")
    with migrated.connect() as conn:
        stepped_down = set(public_tables(conn))
    assert stepped_down - before == set(), (
        f"`downgrade -1` created tables: {sorted(stepped_down - before)}"
    )

    command.upgrade(config, "head")
    with migrated.connect() as conn:
        after = set(public_tables(conn))
    assert after == before, (
        f"one step down and back changed the schema; missing "
        f"{sorted(before - after)}, extra {sorted(after - before)}"
    )


def test_the_archive_schema_kept_the_kisa_tables(migrated: Engine) -> None:
    """Path A archives rather than drops (handover 5.4). If these moved to
    `archive`, the inherited data is still there to look at; if they had been
    dropped, this test is how we would find out."""
    with migrated.connect() as conn:
        rows = conn.execute(
            text(
                """
                select c.relname
                  from pg_class c
                  join pg_namespace n on n.oid = c.relnamespace
                 where n.nspname = 'archive'
                   and c.relkind in ('r', 'p')
                 order by c.relname
                """
            )
        ).scalars()
        archived = set(rows)

    expected = {
        "contracts",
        "candles_1d",
        "candles_1m",
        "watchlists",
        "watchlist_items",
        "paper_runs",
        "signals",
        "chat_messages",
        "saved_views",
        "pinned_widgets",
    }
    assert expected <= archived, f"missing from archive: {sorted(expected - archived)}"


def test_nothing_in_archive_is_reachable_by_a_runtime_role(migrated: Engine) -> None:
    """The retired tables hold the inherited model, which no Fortitude code
    understands. Reading them is a bug, so the grant is gone rather than being
    a matter of discipline."""
    with migrated.connect() as conn:
        granted = conn.execute(
            text(
                """
                select grantee, table_name, privilege_type
                  from information_schema.table_privileges
                 where table_schema = 'archive'
                   and grantee like 'fortitude_%'
                   and grantee <> 'fortitude_migrator'
                 order by grantee, table_name
                """
            )
        ).all()
    assert granted == [], f"runtime roles can still read the archive: {granted}"
