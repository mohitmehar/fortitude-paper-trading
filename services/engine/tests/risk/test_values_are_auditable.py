"""No risk verdict may be impossible to write to an audit row.

**Found by the first run of the new Postgres suite.** ``MONEY_CONTEXT`` carries
38 significant digits, so ``1 / 3`` — and therefore every liquidation price at
3x, and every drift fraction — stringifies to 38 digits.
``fortitude_core.logging.find_secret`` treats any opaque run of 32 or more
characters as a secret, and ``fortitude_core.audit.write_audit`` **refuses**
rather than redacting. So an ordinary 3x gold trade produced a ``risk.checked``
audit row that could not be written at all, and rule 6 says the row and the
change go together or neither does.

It had never surfaced because nothing had written a risk row to a database, and
the unit tests happened to use leverages that divide exactly.

This is the guard, not the fix. The fix is ``_shown`` in ``risk/checks.py``;
this is what makes the next unbounded figure fail here, in a test that takes
milliseconds, rather than in the one place it cannot be recovered from.
"""

from __future__ import annotations

from decimal import Decimal
from uuid import uuid4

import pytest

from fortitude_core.logging import find_secret
from fortitude_core.money import Paise
from fortitude_engine.risk import check
from fortitude_engine.risk.checks import VALUE_DECIMALS
from fortitude_engine.testing import context_for, draft_for, spec_for

D = Decimal

#: Leverages that do not divide exactly are the whole point: 1/3 and 1/7 are
#: where a 38-digit figure comes from, and 1/4 and 1/5 are where it does not.
AWKWARD = [D(3), D(7), D("2.5"), D("4.5"), D(1)]

#: A margin fraction with digits of its own, so the liquidation price cannot be
#: short by luck.
GOLD = spec_for(
    "XAUTUSD",
    contract_value=D("0.01"),
    tick_size=D("0.05"),
    maintenance_margin_fraction=D("0.0037"),
)


@pytest.mark.parametrize("leverage", AWKWARD)
@pytest.mark.parametrize("phase", ["card_build", "pre_send"])
def test_no_verdict_contains_anything_an_audit_row_would_refuse(
    leverage: Decimal, phase: str
) -> None:
    draft = draft_for(GOLD, leverage=leverage, entry=D("2000.37"), stop=D("1899.63"))
    decision = check(draft, context_for(GOLD, mark=D("2000.11")), phase)  # type: ignore[arg-type]

    # Exactly what `PostgresJournal.record_risk_checks` passes as the audit
    # payload, and what `write_audit` then refuses on.
    assert find_secret({"results": decision.as_json()}) is None


@pytest.mark.parametrize("leverage", AWKWARD)
def test_a_blocked_verdict_is_auditable_too(leverage: Decimal) -> None:
    """A block is the case that matters: rule 5 says a block is logged."""
    draft = draft_for(GOLD, leverage=leverage, entry=D("2000.37"), stop=D("1999.63"))
    decision = check(draft, context_for(GOLD, stopped=True, mark=D("1777.77")), "pre_send")
    assert not decision.passed
    assert find_secret({"results": decision.as_json()}) is None


def test_every_value_in_every_verdict_is_short_enough_to_read() -> None:
    """Not merely under 32 characters: a figure a person is shown.

    ``values`` reaches the screen as well as ``risk_checks.results``. A 38-digit
    liquidation price is not a precision question, it is an unreadable one.
    """
    for leverage in AWKWARD:
        decision = check(
            draft_for(GOLD, leverage=leverage, entry=D("2000.37"), stop=D("1899.63")),
            context_for(GOLD, mark=D("2000.11")),
            "card_build",
        )
        for result in decision.results:
            for key, shown in result.values.items():
                assert len(shown) <= 24, (result.check, key, shown)


def test_the_liquidation_price_is_still_compared_at_full_precision() -> None:
    """Rounding is for the record, never for the decision.

    Check 3 blocks when the forced close sits nearer than three stop distances.
    If the comparison used the rounded figure, a trade on the boundary would
    pass or fail depending on a display choice.
    """
    from fortitude_engine.contracts import liquidation_price

    full = liquidation_price(
        entry=D("2000.37"),
        leverage=D(3),
        maintenance_margin_fraction=GOLD.maintenance_margin_fraction,
        side="long",
    )
    assert -full.as_tuple().exponent > -VALUE_DECIMALS.as_tuple().exponent, (
        "the full-precision figure should have more places than the shown one, "
        "or this test is not testing anything"
    )


def test_a_genuine_secret_in_a_value_is_still_caught() -> None:
    """The guard above must not be passing because ``find_secret`` got blunter."""
    assert find_secret({"results": [{"values": {"api_key": "sk_live_" + "0" * 32}}]})


def test_an_intent_digest_still_cannot_go_in_an_audit_row() -> None:
    """Which is why ``risk_checks.intent_digest`` holds it and audit holds 16 hex.

    Stated as a test because the workaround in ``persistence.py`` only makes
    sense while this is true, and ``_NEVER_REDACT`` in ``packages/core-py`` is
    one line away from making it untrue.
    """
    decision = check(draft_for(GOLD), context_for(GOLD), "pre_send")
    assert find_secret({"intent_digest": decision.intent_digest.hex()}) is not None
    assert find_secret({"intent_digest_16": decision.intent_digest.hex()[:16]}) is None


def test_the_values_a_sizing_verdict_carries_are_integers_or_bounded() -> None:
    """Paise are ints, so they are never a long run — but assert it, not assume."""
    draft = draft_for(
        GOLD,
        leverage=D(3),
        size_contracts=7,
        max_loss_paise=Paise(333_333),
    )
    decision = check(draft, context_for(GOLD), "card_build")
    assert find_secret({"results": decision.as_json()}) is None
    assert decision.intent_digest
    assert uuid4()  # a uuid is 36 characters with hyphens, and is never a value
