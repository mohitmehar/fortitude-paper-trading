"""The audit, access and event writers. Handover 6.6.

Three rules shape every function here.

**Always inside the caller's transaction.** Each takes a connection, never an
engine, and never commits. An audit row that is written in its own transaction
can succeed while the change it describes rolls back, or the other way round —
and then the audit log is a record of things that did not happen. Taking the
connection makes "in the same transaction as the change" the only way to call
these.

**Secrets are refused, not redacted.** The log pipeline masks and carries on,
which is right for a log line. An audit row is append-only evidence: a key
written into one cannot be taken out, and the only remedy is rotating the key.
So :func:`write_audit` raises :class:`SecretInAuditPayload` and names the
field.

**The action is a closed set.** ``AuditAction`` is a ``Literal``, so a typo is
a type error rather than a row nobody will ever find again. Adding one is a
code review (6.6), which is why it is not a CHECK constraint — a CHECK would
make it a migration without making it any safer.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any, Final, Literal
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from fortitude_core.logging import find_secret
from fortitude_core.money import MONEY_CONTEXT

__all__ = [
    "AUDITED_DECIMAL_PLACES",
    "Accessor",
    "Actor",
    "AuditAction",
    "Resource",
    "SecretInAuditPayload",
    "Subject",
    "bound_audited_numbers",
    "canonical_payload",
    "emit_event",
    "log_access",
    "payload_hash",
    "write_audit",
]

# "signer" is kept on purpose, in both of these and in the matching CHECK
# constraints. The signer process is gone (ADR 0005) and nothing can write the
# value any more, because nothing runs as that role. But `audit_events` and
# `access_log` are append-only by trigger for every role including the owner
# (rule 6), so a row written before the pivot keeps `actor_kind = 'signer'` for
# as long as the table exists. An append-only log's enum has to stay a superset
# of what was ever written to it: narrowing this would be a type that the
# table's own history contradicts, passing on an empty database and failing on
# the founder's.
ActorKind = Literal["user", "system", "agent", "admin", "signer"]
AccessorKind = Literal["user", "support", "admin", "signer", "system"]

Mode = Literal["manual", "chart", "strategy", "rules", "agent", "link_image", "news", "none"]
StartingPoint = Literal["charts", "news", "research", "link", "strategy", "other"]

# 6.6, verbatim. Extended only in code review.
AuditAction = Literal[
    "card.created",
    "card.approved",
    "card.expired",
    "risk.checked",
    "order.transition",
    "stop.confirmed",
    "stop.replaced",
    # A trader moved his stop (S25). Kept apart from `stop.replaced`, which is
    # the reconciler putting a missing stop back, so S28 can tell the two apart.
    "stop.moved",
    # A stop move that did not happen: the risk engine, the forced-close price
    # or the venue refused it. Rule 6 records the refusal as well as the move.
    "stop.move_refused",
    "stop.missing",
    "position.closed",
    "kill.engaged",
    "kill.released",
    "key.ingested",
    "key.verified",
    "key.revoked",
    "key.decrypted",
    "limits.signed",
    "mandate.signed",
    "admin.approve",
    "admin.revoke",
    "session.created",
    "session.revoked",
    # Module 3 (docs/schema-requests/module-3.md, "Audit actions"). Written by
    # `services/api`, which carried them in `store.MODULE3_EXTRA_ACTIONS`
    # because this file is not its scope. They are the onboarding and settings
    # half of 6.6's list, which predates the paper-trading pivot.
    "admin.decline",
    "consent.accepted",
    "invite.redeemed",
    "paper_account.created",
    "paper_account.reset",
    "preferences.changed",
    "push.subscribed",
    "push.removed",
    "settings.changed",
    # Module 6 (docs/schema-requests/module-6.md, "Beyond the SQL"). The
    # request names `alert.raised`, `alert.read` and `summary.built`;
    # `store.MODULE6_EXTRA_ACTIONS` also carries the four below it, which the
    # api writes today. All seven are added, because the list that matters is
    # what the code writes and not what the request remembered to name.
    # `kill.engaged` and `kill.released` were already here.
    "alert.raised",
    "alert.read",
    "alert.released",
    "summary.built",
    "export.downloaded",
    "admin.viewed",
    "admin.fix_hours",
]


class SecretInAuditPayload(ValueError):
    """A payload or inputs mapping contained something that looks like a secret.

    The message names the field's path. It does not include the value, because
    an exception is logged.
    """


@dataclass(frozen=True, slots=True)
class Actor:
    """Who did it. ``id`` is a uuid for a person, a service name otherwise."""

    kind: ActorKind
    id: str


@dataclass(frozen=True, slots=True)
class Subject:
    """What it was done to: ``Subject("trade_card", str(card_id))``."""

    kind: str
    id: str


@dataclass(frozen=True, slots=True)
class Accessor:
    """Who read it."""

    kind: AccessorKind
    id: str


@dataclass(frozen=True, slots=True)
class Resource:
    """What was read."""

    kind: str
    id: str


_MAX_PAYLOAD_BYTES: Final = 64 * 1024

# ---------------------------------------------------------------------------
# A number is not a credential (RECONCILE item 1c)
# ---------------------------------------------------------------------------

AUDITED_DECIMAL_PLACES: Final = 8
"""How many decimal places a figure keeps in an audit row or an event payload.

The engine arrived at 8 first and for the same two reasons, and this is the
same number in the one place every service passes through:

* ``NUMERIC(38,18)`` holds it, and so does a person reading it - a liquidation
  price to 38 places is not a precision question, it is an unreadable one;
* it is comfortably under ``find_secret``'s 32-character opaque-run threshold,
  which is what made the unbounded figure a *refused* audit row rather than
  merely an ugly one, and refused means the trade failed with it (rule 6).

**It bounds what is recorded, never what is compared.** Every caller computes
on the full value and hands a copy to these writers; nothing here mutates the
mapping it was given, and ``canonical_payload`` is deliberately left alone, so
the full-precision hash the risk engine uses for ``risk_checks.intent_digest``
still distinguishes two drafts that differ in the ninth place.
"""

_QUANTUM: Final = Decimal(1).scaleb(-AUDITED_DECIMAL_PLACES)

_MAX_DEPTH: Final = 12
"""The same ceiling ``fortitude_core.logging`` uses, for the same reason.

Past it the secret check stops looking, so bounding deeper would be bounding
something nothing reads anyway.
"""

# A number and nothing else: an optional sign, digits with at most one dot, and
# an optional exponent. Anchored at both ends, so "0f1e2d3c..." and
# "sk_live_000..." are not numbers and are not touched.
#
# This is the whole of the judgement in 1c. `find_secret` stays exactly as it
# is - a 40-character hex key is still refused, a key under a secret-shaped name
# is still refused - and what changes is that a value which is unambiguously a
# number is shortened to something short enough that the question never arises.
# Making `find_secret` itself tolerant of digit runs would have been the other
# way round: it would have let through a key that happened to be numeric, in
# every log line as well as every audit row.
_NUMBER_RE: Final = re.compile(r"^[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?$")


def _bound_decimal(value: Decimal) -> Decimal:
    """Round to ``AUDITED_DECIMAL_PLACES``, or return ``value`` untouched.

    Untouched in three cases, each on purpose:

    * it already has that many places or fewer, so bounding would only
      reformat it - and a payload that was fine yesterday must hash the same
      today;
    * it is not finite. A NaN in a payload is a bug upstream, and raising here
      would turn that bug into a failed trade, which is exactly the shape of
      the problem this function exists to fix;
    * the rounded figure would not fit 38 significant digits. Nothing this
      system computes is 10^30 of anything, and quietly producing a different
      number would be worse than leaving a long one to be refused.
    """
    if not value.is_finite():
        return value
    exponent = value.as_tuple().exponent
    if not isinstance(exponent, int) or exponent >= -AUDITED_DECIMAL_PLACES:
        return value
    try:
        return value.quantize(_QUANTUM, context=MONEY_CONTEXT)
    except InvalidOperation:
        return value


def _bound_number_text(value: str) -> str:
    """The same bound, for a figure that arrived already stringified.

    Which is the common case: CLAUDE.md's money convention is "strings in
    JSON", so a service that builds its payload the documented way hands over
    ``str(price)`` - and *that* is the form ``find_secret`` was refusing.
    """
    if not _NUMBER_RE.match(value):
        return value
    try:
        parsed = Decimal(value)
    except InvalidOperation:  # pragma: no cover - the regex has already matched
        return value
    bounded = _bound_decimal(parsed)
    return value if bounded is parsed else str(bounded)


def bound_audited_numbers(payload: Mapping[str, Any]) -> dict[str, Any]:
    """A copy of ``payload`` with every number bounded to 8 decimal places.

    RECONCILE item 1c, fixed where every service shares it. ``MONEY_CONTEXT``
    carries 38 significant digits, so one third - and therefore **every
    liquidation price at 3x**, and every drift fraction - stringifies to 38
    characters. ``find_secret`` calls any opaque run of 32 or more a secret and
    :func:`write_audit` refuses rather than redacting, so a plain 3x gold trade
    produced a ``risk.checked`` row that could not be written and failed with
    it. The engine bounded its own shown values; this is the durable half, so
    that the next service to put a computed ``Decimal`` in a payload does not
    rediscover it the first time a division does not terminate.

    Walks mappings, lists, tuples and sets, to the same depth the secret check
    does. ``int`` and ``bool`` are left alone - an integer is exact and paise
    are integers - and so is any string that is not purely a number.
    """
    bounded = _bound(payload, depth=0)
    assert isinstance(bounded, dict)
    return bounded


def _bound(value: Any, *, depth: int) -> Any:
    if depth > _MAX_DEPTH:
        return value

    if isinstance(value, Mapping):
        return {key: _bound(item, depth=depth + 1) for key, item in value.items()}

    # Before the Sequence branch: str and bytes are sequences.
    if isinstance(value, str):
        return _bound_number_text(value)
    if isinstance(value, (bytes, bytearray)):
        return value

    if isinstance(value, Decimal):
        return _bound_decimal(value)

    if isinstance(value, (Sequence, set, frozenset)):
        return type(value)(_bound(item, depth=depth + 1) for item in value)  # type: ignore[call-arg]

    return value


def canonical_payload(payload: Mapping[str, Any]) -> bytes:
    """A stable byte representation, so the same payload always hashes alike.

    Sorted keys and no insignificant whitespace, because ``{"a":1,"b":2}`` and
    ``{"b": 2, "a": 1}`` are the same fact and must not produce two hashes —
    Y2's hash chain is only worth having if it is reproducible.

    ``default=str`` so a UUID, a Decimal or a datetime serialises rather than
    raising. ``Decimal`` becomes its exact digits, which is what R10 wants; a
    float would be the thing we never store in the first place.
    """
    return json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        default=str,
    ).encode("utf-8")


def payload_hash(payload: Mapping[str, Any]) -> bytes:
    """sha256 of :func:`canonical_payload`."""
    return hashlib.sha256(canonical_payload(payload)).digest()


def _refuse_secrets(what: str, value: Mapping[str, Any]) -> None:
    found = find_secret(value)
    if found is not None:
        raise SecretInAuditPayload(
            f"{what} contains something that looks like a secret at {found!r}; "
            f"audit rows are append-only, so this is refused rather than masked"
        )


async def write_audit(
    conn: AsyncConnection,
    *,
    user_id: UUID | None,
    actor: Actor,
    action: AuditAction,
    subject: Subject,
    inputs: Mapping[str, Any],
    payload: Mapping[str, Any],
) -> int:
    """Write one ``audit_events`` row. Returns its id.

    ``inputs`` holds the ids of whatever produced the action — the card, the
    risk check, the mandate version, the agent action — so S28 can walk any
    order back to its cause. It is stored. ``payload`` is only hashed: it is
    the full detail of the change, which may be large and may be sensitive,
    and ``payload_hash`` is enough to prove later that a given payload is the
    one this row was written for.

    Both are checked for secrets, ``payload`` included, even though it is not
    stored — a caller passing a key here has a bug worth finding.

    **Numbers are bounded to eight decimal places first**
    (:func:`bound_audited_numbers`, RECONCILE item 1c). A computed ``Decimal``
    carries 38 significant digits whenever a division does not terminate, and
    an unbounded one is both unreadable in the row and indistinguishable from a
    secret to the check below — which refused the row and, by rule 6, the
    change with it. The row and its hash are therefore over the bounded copy;
    a caller that needs a hash of the exact figures (the risk engine's intent
    digest) calls :func:`payload_hash` itself, which is not bounded.
    """
    inputs = bound_audited_numbers(inputs)
    payload = bound_audited_numbers(payload)

    _refuse_secrets("inputs", inputs)
    _refuse_secrets("payload", payload)

    stored = canonical_payload(inputs)
    if len(stored) > _MAX_PAYLOAD_BYTES:
        raise ValueError(
            f"audit inputs are {len(stored)} bytes, over the {_MAX_PAYLOAD_BYTES} limit; "
            f"put the detail in `payload`, which is hashed rather than stored"
        )

    result = await conn.execute(
        text(
            """
            insert into audit_events
              (user_id, actor_kind, actor_id, action, subject_kind, subject_id,
               inputs, payload_hash)
            values
              (:user_id, :actor_kind, :actor_id, :action, :subject_kind, :subject_id,
               cast(:inputs as jsonb), :payload_hash)
            returning id
            """
        ),
        {
            "user_id": user_id,
            "actor_kind": actor.kind,
            "actor_id": actor.id,
            "action": action,
            "subject_kind": subject.kind,
            "subject_id": subject.id,
            "inputs": stored.decode("utf-8"),
            # prev_hash and hash stay null until Y2 builds the chain (6.6).
            "payload_hash": payload_hash(payload),
        },
    )
    return int(result.scalar_one())


async def log_access(
    conn: AsyncConnection,
    *,
    user_id: UUID,
    accessor: Accessor,
    resource: Resource,
    purpose: str,
    visible_to_user: bool = True,
) -> int:
    """Write one ``access_log`` row. Returns its id.

    S32 shows him this list, which is the whole reason the table exists: "no
    one reads your data without you seeing it". ``visible_to_user`` defaults to
    true and a caller has to say otherwise on purpose.
    """
    if not purpose.strip():
        raise ValueError("access_log needs a purpose; it is what he reads on S32")

    result = await conn.execute(
        text(
            """
            insert into access_log
              (user_id, accessor_kind, accessor_id, resource_kind, resource_id,
               purpose, visible_to_user)
            values
              (:user_id, :accessor_kind, :accessor_id, :resource_kind, :resource_id,
               :purpose, :visible_to_user)
            returning id
            """
        ),
        {
            "user_id": user_id,
            "accessor_kind": accessor.kind,
            "accessor_id": accessor.id,
            "resource_kind": resource.kind,
            "resource_id": resource.id,
            "purpose": purpose,
            "visible_to_user": visible_to_user,
        },
    )
    return int(result.scalar_one())


async def emit_event(
    conn: AsyncConnection,
    *,
    user_id: UUID,
    name: str,
    mode: Mode = "none",
    starting_point: StartingPoint | None = None,
    screen_id: str | None = None,
    session_id: UUID | None = None,
    props: Mapping[str, Any] | None = None,
) -> int:
    """Write one ``events`` row. Returns its id.

    ``stated_preference`` is copied from ``user_preferences`` here rather than
    being passed in, which is the point of doing it in the writer: Z2 compares
    what he said he wanted with what he did, and that comparison is worthless
    if the stated preference is whatever the caller happened to have to hand.
    A later change of mind does not rewrite the past, because each row keeps
    what was true when it was written.
    """
    # Bounded for the same reason as an audit payload (RECONCILE item 1c):
    # `events.props` is where a service puts the figure it is reporting, and a
    # 38-digit one reads as a secret and takes the event with it.
    body = bound_audited_numbers(props or {})
    _refuse_secrets("props", body)

    result = await conn.execute(
        text(
            """
            insert into events
              (user_id, name, mode, starting_point, stated_preference,
               session_id, screen_id, props)
            select
              :user_id, :name, :mode, :starting_point,
              coalesce(p.decide_modes, '{}'),
              :session_id, :screen_id, cast(:props as jsonb)
              from (select 1) as one
              left join user_preferences p on p.user_id = :user_id
            returning id
            """
        ),
        {
            "user_id": user_id,
            "name": name,
            "mode": mode,
            "starting_point": starting_point,
            "session_id": session_id,
            "screen_id": screen_id,
            "props": canonical_payload(body).decode("utf-8"),
        },
    )
    return int(result.scalar_one())
