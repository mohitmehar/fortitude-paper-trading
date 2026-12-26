"""A computed ``Decimal`` must be writable to an audit row. RECONCILE item 1c.

``MONEY_CONTEXT`` carries 38 significant digits, so one third stringifies to 38
characters - and **every liquidation price at 3x is one third of something**, as
is every drift fraction. ``find_secret`` treats any opaque run of 32 or more as
a secret and ``write_audit`` refuses rather than redacting, so rule 6 took the
trade down with the audit row it could not write. An ordinary 3x gold trade
failed outright, and the unit tests had missed it only because they happened to
use leverages that divide exactly.

The engine fixed its own case by bounding the figures it *shows* to 8 dp. This
is the durable half, in ``fortitude_core.audit``, so that the next service to
put a computed ``Decimal`` in a payload does not rediscover it: the audit
writers bound numbers in the payload before they ask whether anything in it
looks like a secret.

**The thing this must not do is blunt the detection.** A number is not a
credential, but a 40-character hex key still is, and so is a key under a
secret-shaped name. ``find_secret`` itself is untouched - the fix changes what
is handed to it, and only for values that are unambiguously numbers - and the
second half of this file is the test of that.
"""

from __future__ import annotations

from collections.abc import Mapping
from decimal import Decimal, localcontext
from typing import Any
from uuid import uuid4

import pytest

from fortitude_core.audit import (
    AUDITED_DECIMAL_PLACES,
    Actor,
    SecretInAuditPayload,
    Subject,
    bound_audited_numbers,
    canonical_payload,
    emit_event,
    write_audit,
)
from fortitude_core.logging import find_secret
from fortitude_core.money import MONEY_CONTEXT

D = Decimal

#: ``find_secret``'s threshold. Written as a number rather than imported,
#: because what is being pinned is the behaviour and not the constant's name.
OPAQUE_RUN = 32


def liquidation_price(*, entry: Decimal, leverage: Decimal, mmr: Decimal) -> Decimal:
    """``E x (1 - 1/L + mmr)`` for a long, exactly as the engine computes it.

    Written out here rather than imported: ``fortitude_engine.contracts`` is a
    service and this is ``packages/core-py``. What matters is that the figure is
    the real one, computed in the real context - not that the two call sites
    share code.

    ``localcontext(MONEY_CONTEXT)`` because that is where the 38 digits come
    from and where the sizing path runs (``fortitude_core.contracts``'s
    ``size_for_loss`` opens exactly this block). Under the interpreter default
    of 28 the same figure comes out at a 30-character run - under the
    threshold, which is precisely why this never showed up until something ran
    for real.
    """
    with localcontext(MONEY_CONTEXT):
        reciprocal = MONEY_CONTEXT.divide(D(1), leverage)
        return MONEY_CONTEXT.multiply(entry, D(1) - reciprocal + mmr)


#: Gold at 3x with a margin fraction that has digits of its own, so the
#: liquidation price cannot come out short by luck. The same figures the
#: engine's ``test_values_are_auditable`` uses.
GOLD_LIQ_3X = liquidation_price(entry=D("2000.37"), leverage=D(3), mmr=D("0.0037"))


class _FakeResult:
    def __init__(self, value: int) -> None:
        self._value = value

    def scalar_one(self) -> int:
        return self._value


class _RecordingConn:
    """Just enough of ``AsyncConnection`` for the writers, and it records.

    The writers take a connection precisely so they cannot open a transaction
    of their own, so there is nothing else to fake. What this test wants from it
    is the parameters: whether the row that *would* have been written carries
    the bounded figure.
    """

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    async def execute(self, _statement: Any, params: Mapping[str, Any]) -> _FakeResult:
        self.calls.append(dict(params))
        return _FakeResult(1)


async def write(
    inputs: Mapping[str, Any], payload: Mapping[str, Any]
) -> tuple[_RecordingConn, int]:
    conn = _RecordingConn()
    row_id = await write_audit(
        conn,  # type: ignore[arg-type]
        user_id=uuid4(),
        actor=Actor("system", "engine"),
        action="risk.checked",
        subject=Subject("trade_card", str(uuid4())),
        inputs=inputs,
        payload=payload,
    )
    return conn, row_id


# ---------------------------------------------------------------------------
# The trap itself
# ---------------------------------------------------------------------------


class TestTheLiquidationPriceAtThreeTimes:
    def test_the_figure_really_is_long_enough_to_have_been_refused(self) -> None:
        """Or this file tests nothing.

        If ``MONEY_CONTEXT`` is ever narrowed, this fails and the fixture needs
        rethinking rather than quietly passing for the wrong reason.
        """
        shown = str(GOLD_LIQ_3X)
        assert len(shown) >= OPAQUE_RUN, shown
        assert find_secret({"liquidation_price": shown}) is not None, (
            "an unbounded payload should still be refused by find_secret; the "
            "fix is what we hand it, not what it looks for"
        )

    @pytest.mark.parametrize("leverage", [D(3), D(7), D(6), D("1.5")])
    def test_a_bounded_payload_is_accepted(self, leverage: Decimal) -> None:
        """Leverages that do not divide exactly are the whole point. The unit
        tests that missed this used 2x, 4x and 5x."""
        price = liquidation_price(entry=D("2000.37"), leverage=leverage, mmr=D("0.0037"))
        assert find_secret({"liquidation_price": str(price)}) is not None, (
            f"{leverage}x does not produce a refusable figure, so this case proves nothing"
        )
        bounded = bound_audited_numbers({"liquidation_price": str(price)})
        assert find_secret(bounded) is None, bounded

    async def test_write_audit_no_longer_refuses_an_ordinary_3x_trade(self) -> None:
        """The failure as it actually happened: a ``risk.checked`` row for a
        plain 3x gold trade, which took the trade with it (rule 6)."""
        conn, row_id = await write(
            {"card_id": str(uuid4()), "phase": "card_build"},
            {"liquidation_price": str(GOLD_LIQ_3X), "leverage": "3"},
        )
        assert row_id == 1
        assert conn.calls

    async def test_the_same_figure_as_a_decimal_is_bounded_too(self) -> None:
        """A ``Decimal`` never reached ``find_secret`` - it only looks at
        strings - so it was written into the row at its full 38 digits instead.
        Unreadable rather than refused, which is the quieter half of the bug."""
        conn, _ = await write({"liquidation_price": GOLD_LIQ_3X}, {})
        stored = conn.calls[0]["inputs"]
        assert str(GOLD_LIQ_3X) not in stored
        assert "1340.98136900" in stored

    def test_the_bound_is_a_figure_a_person_can_read(self) -> None:
        bounded = bound_audited_numbers({"liquidation_price": GOLD_LIQ_3X})
        shown = str(bounded["liquidation_price"])
        assert len(shown) <= 24, shown
        assert -int(D(shown).as_tuple().exponent) <= AUDITED_DECIMAL_PLACES

    def test_the_callers_own_value_is_untouched(self) -> None:
        """Rounding is for the record, never for the decision. A writer that
        mutated its argument would silently round the figure the risk engine
        then compares against."""
        payload = {"liquidation_price": GOLD_LIQ_3X}
        bound_audited_numbers(payload)
        assert payload["liquidation_price"] == GOLD_LIQ_3X

    def test_a_drift_fraction_too(self) -> None:
        """The other non-terminating figure RECONCILE 1c names."""
        drift = MONEY_CONTEXT.multiply(MONEY_CONTEXT.divide(D(1), D(3)), D("0.5"))
        assert find_secret(bound_audited_numbers({"drift": str(drift)})) is None


class TestWhatIsLeftAlone:
    @pytest.mark.parametrize(
        "value",
        ["100.50", "0", "-12.5", "1E+2", "2000.37", "0.00000001", "9123456789"],
    )
    def test_a_number_that_already_fits_is_byte_for_byte_unchanged(self, value: str) -> None:
        """Bounding is not reformatting. A payload whose figures were already
        short has to hash to what it hashed to yesterday."""
        assert bound_audited_numbers({"v": value}) == {"v": value}

    @pytest.mark.parametrize(
        "payload",
        [
            {"max_loss_paise": 250_000},
            {"from_state": "approved", "to_state": "sent"},
            {"reason": "the price moved more than half the stop distance"},
            {"card_id": "3f2504e0-4f89-11d3-9a0c-0305e82c3301"},
            {"ts": "2026-11-07T12:00:00+00:00"},
            {"ok": True, "nothing": None},
        ],
    )
    def test_the_fields_an_audit_row_is_made_of(self, payload: dict[str, Any]) -> None:
        assert bound_audited_numbers(payload) == payload

    def test_it_walks_lists_and_nested_mappings(self) -> None:
        """``risk_checks.results`` is a list of per-check objects, each with a
        ``values`` mapping. That is where the 38-digit figure actually lived."""
        payload = {
            "results": [
                {"check": "liquidation_distance", "values": {"liq": str(GOLD_LIQ_3X)}},
                {"check": "leverage", "values": {"leverage": "3"}},
            ]
        }
        assert find_secret(bound_audited_numbers(payload)) is None

    def test_it_is_idempotent(self) -> None:
        once = bound_audited_numbers({"liq": GOLD_LIQ_3X})
        assert bound_audited_numbers(once) == once

    def test_a_non_finite_decimal_survives_rather_than_raising(self) -> None:
        """A NaN in a payload is a bug upstream. Raising on it here would turn
        that bug into a failed trade, which is the whole shape of 1c."""
        value = bound_audited_numbers({"v": D("NaN")})["v"]
        assert isinstance(value, Decimal)
        assert value.is_nan()

    def test_canonical_payload_is_deliberately_not_bounded(self) -> None:
        """``payload_hash`` is also how ``risk_checks.intent_digest`` is built,
        and an intent digest that ignored everything past the eighth decimal
        place would call two different drafts the same intent. The bounding
        belongs to the audit row, not to the hash function."""
        assert str(GOLD_LIQ_3X).encode() in canonical_payload({"liq": GOLD_LIQ_3X})


# ---------------------------------------------------------------------------
# What must still be refused
# ---------------------------------------------------------------------------


class TestTheDetectionIsNotWeakened:
    #: Shaped like a real key, and not one. 40 hex characters, mixed case.
    #:
    #: Mixed case matters and is not this fix's doing: ``_IDENTIFIER_RE`` lets
    #: through exactly 40 characters of *lowercase* hex, because that is a git
    #: sha and every log line carries one. So an all-lowercase 40-hex run was
    #: already allowed before this change and still is, and a key with one
    #: upper-case character in it was already refused and still is.
    HEX_KEY = "0F1e2d3c4b5a69788796a5b4c3d2e1f0a9b8c7d6"
    JWT = "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dBjftJeZ4CVPmB92K27u"

    def test_a_forty_character_hex_key_is_still_a_secret(self) -> None:
        assert len(self.HEX_KEY) == 40
        assert find_secret(bound_audited_numbers({"note": self.HEX_KEY})) is not None

    async def test_and_write_audit_still_refuses_it(self) -> None:
        with pytest.raises(SecretInAuditPayload):
            await write({"note": self.HEX_KEY}, {})
        with pytest.raises(SecretInAuditPayload):
            await write({}, {"note": self.HEX_KEY})

    @pytest.mark.parametrize(
        "payload",
        [
            {"api_key": "x"},
            {"delta_api_secret": "x"},
            {"authorization": "x"},
            {"password": "x"},
            {"otp": "x"},
            {"dek_ciphertext": "x"},
        ],
    )
    async def test_a_secret_by_name_is_still_refused(self, payload: dict[str, Any]) -> None:
        with pytest.raises(SecretInAuditPayload):
            await write(payload, {})

    async def test_a_jwt_is_still_refused(self) -> None:
        with pytest.raises(SecretInAuditPayload):
            await write({"note": self.JWT}, {})

    async def test_an_intent_digest_still_cannot_go_in_an_audit_row(self) -> None:
        """64 hex characters. The engine's ``persistence.py`` puts 16 of them in
        the audit row and the full digest in ``risk_checks``, and that
        workaround only makes sense while this is true."""
        with pytest.raises(SecretInAuditPayload):
            await write({"intent_digest": "a" * 64}, {})

    def test_a_long_run_of_digits_with_no_decimal_point_is_still_refused(self) -> None:
        """The line is drawn here on purpose.

        Bounding only shortens a figure with more than
        ``AUDITED_DECIMAL_PLACES`` decimal places, so an integer run is
        untouched and ``find_secret`` still calls it opaque. No money figure in
        this system is 10^33 of anything, and a key that happens to be all
        digits is still a key.

        34 rather than 40 digits because of the git-sha allowance described
        above, which has nothing to do with this fix.
        """
        assert find_secret(bound_audited_numbers({"v": "1" * 34})) is not None

    async def test_props_are_bounded_and_still_checked(self) -> None:
        """``emit_event`` writes ``events.props``, which is a payload like any
        other and had the same trap in it."""
        conn = _RecordingConn()
        await emit_event(
            conn,  # type: ignore[arg-type]
            user_id=uuid4(),
            name="risk.checked",
            props={"liquidation_price": str(GOLD_LIQ_3X)},
        )
        assert str(GOLD_LIQ_3X) not in conn.calls[0]["props"]

        with pytest.raises(SecretInAuditPayload):
            await emit_event(
                _RecordingConn(),  # type: ignore[arg-type]
                user_id=uuid4(),
                name="risk.checked",
                props={"api_key": "x"},
            )
