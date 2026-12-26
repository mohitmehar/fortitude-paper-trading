"""The order state machine, and the bracket's own status (O2, O3).

The table is the spec's, with the signer removed. It is data rather than a
chain of ``if`` statements for one reason: an illegal transition has to be
*detectable*. :class:`IllegalTransition` is raised and an audit row is written,
so a bug that tries to fill a cancelled order shows up as an exception and a
row rather than as a position nobody meant to open.

Terminal states are ``protected``, ``rejected`` and ``cancelled``. ``filled``
is **not** terminal, and that is the point of R5: a filled entry whose stop the
venue has not confirmed is an unprotected position, and the reconciler has 30
seconds to fix it.
"""

from __future__ import annotations

from typing import Final, Literal

__all__ = [
    "BRACKET_STATUSES",
    "TERMINAL_STATES",
    "TRANSITIONS",
    "BracketStatus",
    "IllegalTransition",
    "OrderState",
    "assert_legal",
    "is_legal",
    "is_open",
]

OrderState = Literal[
    "proposed",
    "checked",
    "approved",
    "rejected",
    "cancelled",
    "sent",
    "partly_filled",
    "filled",
    "protected",
]

BracketStatus = Literal[
    "pending", "resting", "stop_confirmed", "stop_missing", "user_cancelled_once", "closed"
]

BRACKET_STATUSES: Final[tuple[BracketStatus, ...]] = (
    "pending",
    "resting",
    "stop_confirmed",
    "stop_missing",
    "user_cancelled_once",
    "closed",
)

TERMINAL_STATES: Final[frozenset[OrderState]] = frozenset({"protected", "rejected", "cancelled"})

#: ``from -> {to}``. Every edge here appears in the spec's state table.
TRANSITIONS: Final[dict[OrderState, frozenset[OrderState]]] = {
    "proposed": frozenset({"checked", "rejected"}),
    # A card can expire or be repriced before it is ever approved.
    "checked": frozenset({"approved", "cancelled", "rejected"}),
    # pre_send failing, STOP being pressed, or the venue refusing.
    "approved": frozenset({"sent", "rejected", "cancelled"}),
    "sent": frozenset({"partly_filled", "filled", "rejected", "cancelled"}),
    "partly_filled": frozenset({"filled", "cancelled"}),
    # `filled` is not terminal: it becomes `protected` only once the venue
    # confirms a stop for the full filled size (R5).
    "filled": frozenset({"protected", "cancelled"}),
    "protected": frozenset({"cancelled"}),
    "rejected": frozenset(),
    "cancelled": frozenset(),
}


class IllegalTransition(RuntimeError):
    """A state change the machine does not allow. Written to the audit log.

    The message names both states, because the useful question afterwards is
    always "what did the code think the order was doing?".
    """

    def __init__(self, order_id: str, from_state: str, to_state: str) -> None:
        self.order_id = order_id
        self.from_state = from_state
        self.to_state = to_state
        super().__init__(f"{order_id}: {from_state} -> {to_state} is not a legal transition")


def is_legal(from_state: OrderState, to_state: OrderState) -> bool:
    return to_state in TRANSITIONS.get(from_state, frozenset())


def assert_legal(order_id: str, from_state: OrderState, to_state: OrderState) -> None:
    if not is_legal(from_state, to_state):
        raise IllegalTransition(order_id, from_state, to_state)


def is_open(state: OrderState) -> bool:
    """Whether the order could still fill or still needs attention."""
    return state not in TERMINAL_STATES
