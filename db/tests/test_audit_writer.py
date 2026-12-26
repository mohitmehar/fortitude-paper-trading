"""The three writers in ``fortitude_core.audit``, against a real database.

F3's "Done when" names two properties: the audit row is written in the same
transaction as the change, and a secret in the payload raises. Both are here,
and the first is tested by rolling the transaction back and showing the audit
row went with it — which is the only way to tell "same transaction" from
"written just afterwards, usually".
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from db.tests.conftest import SEED_ROLE
from fortitude_core.audit import (
    Accessor,
    Actor,
    Resource,
    SecretInAuditPayload,
    Subject,
    canonical_payload,
    emit_event,
    log_access,
    payload_hash,
    write_audit,
)

pytestmark = pytest.mark.db


@pytest.fixture
async def engine(migrated: Engine) -> AsyncIterator[AsyncEngine]:
    """An async engine as the owner, on the database ``migrated`` built.

    Its URL is taken from ``migrated`` rather than from ``database_url``, so
    this connects as the same role — ``fortitude_migrator`` — whether CI handed
    over a superuser URL or a laptop handed over the migrator's. See
    ``_as_migrator`` in ``conftest.py``.
    """
    url = migrated.url.render_as_string(hide_password=False)
    async_engine = create_async_engine(url, future=True)
    yield async_engine
    await async_engine.dispose()


async def _seeded_user(engine: AsyncEngine) -> UUID:
    """A committed user, made through the async engine so the tests below can
    see it. Cleaned up by the caller's rollback where there is one."""
    new_id = uuid4()
    async with engine.begin() as conn:
        await conn.execute(text(f"set local role {SEED_ROLE}"))
        await conn.execute(
            text(
                "insert into users (id, email, display_name, role, status) "
                "values (:id, :email, 'Audit Test', 'user', 'active')"
            ),
            {"id": new_id, "email": f"{new_id}@fortitude.test"},
        )
    return new_id


# ---------------------------------------------------------------------------
# The same transaction
# ---------------------------------------------------------------------------


async def test_the_audit_row_rolls_back_with_the_change(engine: AsyncEngine) -> None:
    """The property that matters. If the writer opened its own transaction, the
    audit row would survive a rolled-back change and the log would describe
    something that never happened."""
    owner = await _seeded_user(engine)
    card_id = uuid4()

    async with engine.connect() as conn:
        transaction = await conn.begin()
        await conn.execute(text(f"set local role {SEED_ROLE}"))
        audit_id = await write_audit(
            conn,
            user_id=owner,
            actor=Actor("system", "engine"),
            action="card.created",
            subject=Subject("trade_card", str(card_id)),
            inputs={"trade_card_id": str(card_id)},
            payload={"side": "long", "size_contracts": 1},
        )
        assert audit_id > 0
        await transaction.rollback()

    async with engine.begin() as conn:
        await conn.execute(text(f"set local role {SEED_ROLE}"))
        still_there = await conn.execute(
            text("select count(*) from audit_events where id = :id"), {"id": audit_id}
        )
        assert still_there.scalar() == 0, "the audit row outlived the transaction it belonged to"


async def test_write_audit_stores_inputs_and_hashes_the_payload(engine: AsyncEngine) -> None:
    owner = await _seeded_user(engine)
    payload = {"entry": Decimal("100.5"), "max_loss_paise": 250_000}

    async with engine.connect() as conn:
        transaction = await conn.begin()
        await conn.execute(text(f"set local role {SEED_ROLE}"))
        audit_id = await write_audit(
            conn,
            user_id=owner,
            actor=Actor("user", str(owner)),
            action="card.approved",
            subject=Subject("trade_card", "abc"),
            inputs={"approval_kind": "tap"},
            payload=payload,
        )
        row = (
            await conn.execute(
                text(
                    "select user_id, actor_kind, actor_id, action, subject_kind, "
                    "inputs, payload_hash, prev_hash, hash "
                    "from audit_events where id = :id"
                ),
                {"id": audit_id},
            )
        ).one()
        await transaction.rollback()

    assert row.user_id == owner
    assert row.actor_kind == "user"
    assert row.action == "card.approved"
    assert row.inputs == {"approval_kind": "tap"}
    assert bytes(row.payload_hash) == payload_hash(payload)
    # 6.6: the chain columns are filled by Y2, not here.
    assert row.prev_hash is None
    assert row.hash is None


async def test_the_payload_hash_does_not_depend_on_key_order() -> None:
    """Y2's hash chain is only worth having if it is reproducible."""
    assert payload_hash({"a": 1, "b": 2}) == payload_hash({"b": 2, "a": 1})


async def test_a_decimal_hashes_as_its_exact_digits() -> None:
    """R10. A float here would be the one thing we never store."""
    assert b'"100.50"' in canonical_payload({"price": Decimal("100.50")})


# ---------------------------------------------------------------------------
# Secrets are refused
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("field", "body"),
    [
        ("a key by name", {"api_key": "x"}),
        ("a secret by name", {"delta_api_secret": "x"}),
        ("a signature", {"signature": "x"}),
        ("a nested key", {"venue": {"credentials": {"api_key": "x"}}}),
        ("a key in a list", {"attempts": [{"token": "x"}]}),
        ("a ciphertext", {"secret_ciphertext": "x"}),
        ("a dek", {"dek_ciphertext": "x"}),
        # By shape, not by name: this is what a leaked key actually looks like
        # when someone puts it in a field called something innocent.
        ("a long opaque run", {"note": "aBcDeF1234567890aBcDeF1234567890aBcD"}),
    ],
)
async def test_a_secret_in_the_payload_raises(
    engine: AsyncEngine, field: str, body: dict[str, object]
) -> None:
    owner = await _seeded_user(engine)

    async with engine.connect() as conn:
        transaction = await conn.begin()
        await conn.execute(text(f"set local role {SEED_ROLE}"))
        with pytest.raises(SecretInAuditPayload):
            await write_audit(
                conn,
                user_id=owner,
                actor=Actor("signer", "signer"),
                action="key.ingested",
                subject=Subject("venue_connection", str(uuid4())),
                inputs={"venue_connection_id": str(uuid4())},
                payload=body,
            )
        await transaction.rollback()


async def test_a_secret_in_inputs_raises_too(engine: AsyncEngine) -> None:
    """`inputs` is the half that is stored, so this is the worse one."""
    owner = await _seeded_user(engine)

    async with engine.connect() as conn:
        transaction = await conn.begin()
        await conn.execute(text(f"set local role {SEED_ROLE}"))
        with pytest.raises(SecretInAuditPayload) as caught:
            await write_audit(
                conn,
                user_id=owner,
                actor=Actor("signer", "signer"),
                action="key.verified",
                subject=Subject("venue_connection", "abc"),
                inputs={"api_key": "whatever"},
                payload={},
            )
        await transaction.rollback()

    message = str(caught.value)
    assert "inputs" in message
    assert "api_key" in message
    # The exception is logged, so it names the field and not the value.
    assert "whatever" not in message


async def test_the_identifiers_an_audit_row_needs_are_not_refused(engine: AsyncEngine) -> None:
    """A guard on the guard: if the detector were too eager, every real audit
    row would be refused and the tests above would pass for the wrong reason."""
    owner = await _seeded_user(engine)

    async with engine.connect() as conn:
        transaction = await conn.begin()
        await conn.execute(text(f"set local role {SEED_ROLE}"))
        audit_id = await write_audit(
            conn,
            user_id=owner,
            actor=Actor("system", "engine"),
            action="order.transition",
            subject=Subject("order", "F01JBQW7X9MKDPZ2V4N6TH8SRC"),
            inputs={
                "order_id": str(uuid4()),
                "trade_card_id": str(uuid4()),
                "client_order_id": "F01JBQW7X9MKDPZ2V4N6TH8SRC",
                "git_sha": "0f1e2d3c4b5a69788796a5b4c3d2e1f00f1e2d3c",
                "from_state": "approved",
                "to_state": "sent",
            },
            payload={"venue_order_id": "123456789"},
        )
        assert audit_id > 0
        await transaction.rollback()


# ---------------------------------------------------------------------------
# log_access and emit_event
# ---------------------------------------------------------------------------


async def test_log_access_needs_a_purpose(engine: AsyncEngine) -> None:
    """S32 shows him this list. A row saying someone read his data without
    saying why is worse than no row."""
    owner = await _seeded_user(engine)

    async with engine.connect() as conn:
        transaction = await conn.begin()
        await conn.execute(text(f"set local role {SEED_ROLE}"))
        with pytest.raises(ValueError, match="purpose"):
            await log_access(
                conn,
                user_id=owner,
                accessor=Accessor("admin", "admin-1"),
                resource=Resource("position", str(uuid4())),
                purpose="   ",
            )
        await transaction.rollback()


async def test_log_access_writes_a_visible_row(engine: AsyncEngine) -> None:
    owner = await _seeded_user(engine)

    async with engine.connect() as conn:
        transaction = await conn.begin()
        await conn.execute(text(f"set local role {SEED_ROLE}"))
        row_id = await log_access(
            conn,
            user_id=owner,
            accessor=Accessor("support", "support-1"),
            resource=Resource("strategy_version", str(uuid4())),
            purpose="he asked us why the backtest looked wrong",
        )
        row = (
            await conn.execute(
                text(
                    "select user_id, accessor_kind, purpose, visible_to_user "
                    "from access_log where id = :id"
                ),
                {"id": row_id},
            )
        ).one()
        await transaction.rollback()

    assert row.user_id == owner
    assert row.accessor_kind == "support"
    assert row.visible_to_user is True


async def test_emit_event_copies_the_stated_preference(engine: AsyncEngine) -> None:
    """Z2 compares what he said he wanted with what he did. That comparison is
    worthless if the stated preference is whatever the caller had to hand, so
    the writer reads it from user_preferences."""
    owner = await _seeded_user(engine)

    async with engine.begin() as conn:
        await conn.execute(text(f"set local role {SEED_ROLE}"))
        await conn.execute(
            text(
                "insert into user_preferences (user_id, decide_modes) "
                "values (:u, array['charts','news'])"
            ),
            {"u": owner},
        )

    async with engine.connect() as conn:
        transaction = await conn.begin()
        await conn.execute(text(f"set local role {SEED_ROLE}"))
        event_id = await emit_event(
            conn,
            user_id=owner,
            name="card_viewed",
            mode="chart",
            starting_point="charts",
            screen_id="S14",
            props={"instrument": "SILVER"},
        )
        row = (
            await conn.execute(
                text(
                    "select name, mode, starting_point, stated_preference, screen_id, props "
                    "from events where id = :id"
                ),
                {"id": event_id},
            )
        ).one()
        await transaction.rollback()

    assert row.name == "card_viewed"
    assert row.mode == "chart"
    assert row.starting_point == "charts"
    assert row.stated_preference == ["charts", "news"]
    assert row.props == {"instrument": "SILVER"}


async def test_emit_event_works_for_a_user_with_no_preferences(engine: AsyncEngine) -> None:
    """G5 is optional. A LEFT JOIN that became an INNER JOIN would silently
    stop recording events for anyone who skipped the question."""
    owner = await _seeded_user(engine)

    async with engine.connect() as conn:
        transaction = await conn.begin()
        await conn.execute(text(f"set local role {SEED_ROLE}"))
        event_id = await emit_event(conn, user_id=owner, name="signed_in")
        row = (
            await conn.execute(
                text("select stated_preference, mode from events where id = :id"),
                {"id": event_id},
            )
        ).one()
        await transaction.rollback()

    assert row.stated_preference == []
    assert row.mode == "none"
