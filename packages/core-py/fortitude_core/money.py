"""Exact money (R10).

Two representations, and nothing else:

- **Rupees are an integer number of paise**, carried as ``Paise`` (an ``int``),
  stored as ``BIGINT`` in a ``*_paise`` column, and sent as an integer or a
  digit string in JSON.
- **USD prices, contract values, fees and rates are exact decimals**, carried as
  ``decimal.Decimal`` in a 38-digit context, stored as ``NUMERIC(38,18)``, and
  sent as strings in JSON.

There is no float in this module, and ``scripts/check_no_float_money.py``
rejects one if it ever appears. That is not fastidiousness: a position's rupee
loss is computed from a stop distance, a contract value, a fee rate and an FX
rate, and a binary float cannot hold 0.01 exactly. The error is small and it
lands on the one figure the trader is making his decision from.

**Two rounding directions, and they point opposite ways on purpose.** A size
rounds **down**, so a position is never bigger than the risk he agreed to. A
loss rounds **up**, so "most you can lose" is never smaller than the truth. Both
round against the trade. Getting either backwards is a bug that only shows up as
money.
"""

from __future__ import annotations

from decimal import ROUND_CEILING, ROUND_DOWN, Context, Decimal, InvalidOperation
from typing import Final, NewType

__all__ = [
    "MONEY_CONTEXT",
    "PAISE_PER_RUPEE",
    "Paise",
    "add",
    "bps_of",
    "cost_paise_round_up",
    "decimal_str",
    "format_paise",
    "loss_paise_round_up",
    "paise_to_rupees",
    "parse_decimal",
    "rupees_to_paise",
    "size_round_down",
]

Paise = NewType("Paise", int)
"""An integer number of paise. 100 paise is one rupee."""

PAISE_PER_RUPEE: Final = 100

MONEY_CONTEXT: Final = Context(prec=38)
"""38 significant digits, matching ``NUMERIC(38,18)``.

If this were narrower than the column, Python would round a value Postgres
accepted and the two would disagree about what was stored.
"""

_RUPEE: Final = "₹"
_EXPONENT_LIMIT: Final = 30


def _require_decimal(value: Decimal, what: str) -> None:
    """Refuse a float at the boundary rather than quietly converting it.

    ``Decimal(0.1)`` is 0.1000000000000000055511151231257827, which is the whole
    problem. A caller that has a float has already lost precision somewhere
    upstream, and this is the place to notice.
    """
    if not isinstance(value, Decimal):
        raise TypeError(f"{what} must be a Decimal, not {type(value).__name__}; floats lose paise")
    if not value.is_finite():
        raise ValueError(f"{what} must be finite, got {value}")


def parse_decimal(text: str) -> Decimal:
    """Parse the decimal strings JSON and the database carry.

    Refuses NaN and infinity, which ``Decimal`` would otherwise accept happily
    and carry all the way into a sizing calculation.
    """
    if not isinstance(text, str):
        raise TypeError(f"expected a decimal string, not {type(text).__name__}; use a Decimal")
    try:
        value = Decimal(text)
    except InvalidOperation as error:
        raise ValueError(f"not a decimal: {text!r}") from error
    if not value.is_finite():
        raise ValueError(f"not a finite decimal: {text!r}")
    return value


def decimal_str(value: Decimal) -> str:
    """Render a Decimal as plain digits, never in exponent form.

    ``str(Decimal("1E-18"))`` is ``"1E-18"``, which the ``decimal_str`` pattern
    in ``packages/schemas/json/common.v1.json`` does not accept. Contract values
    and funding rates routinely carry exponents after arithmetic, so this is the
    one way a Decimal reaches the wire.
    """
    _require_decimal(value, "value")
    exponent = value.as_tuple().exponent
    # `exponent` is an int for any finite Decimal; the guard above ensures that.
    assert isinstance(exponent, int)
    if exponent > 0:
        value = value.quantize(Decimal(1), context=MONEY_CONTEXT)
    elif exponent < -_EXPONENT_LIMIT:
        raise ValueError(f"more precision than NUMERIC(38,18) can hold: {value}")
    return f"{value:f}"


def rupees_to_paise(rupees: Decimal) -> Paise:
    """Exact rupees to paise. Refuses anything finer than a paise."""
    _require_decimal(rupees, "rupees")
    scaled = rupees.scaleb(2, MONEY_CONTEXT)
    if scaled != scaled.to_integral_value():
        raise ValueError(f"{rupees} is not a whole paise amount")
    return Paise(int(scaled))


def paise_to_rupees(paise: Paise) -> Decimal:
    """Paise to exact rupees, for arithmetic that mixes with USD decimals."""
    return Decimal(int(paise)).scaleb(-2, MONEY_CONTEXT)


def cost_paise_round_up(rupees: Decimal) -> Paise:
    """A cost in rupees to paise, rounded **up** to the whole paise.

    The third rounding direction, and it needs to be distinct from the other
    two. ``loss_paise_round_up`` rounds to the whole *rupee*, which is right for
    the one headline figure the trader agrees to ("most you can lose: Rs 472")
    and wrong for the breakdown beside it: a fee of 41 paise shown as Rs 1, four
    times over, is a card whose parts visibly disagree with its total.

    So the headline rounds to the rupee and every component rounds to the paise,
    and both round **against the trade** — a cost shown smaller than it is, is
    the error that can cost him money.

    A consequence worth stating: because each component rounds up
    independently, the components can sum to a paise or two more than the exact
    total. That is the honest direction, and it is asserted in
    ``test_contracts.py`` rather than left as a surprise.
    """
    _require_decimal(rupees, "rupees")
    negative = rupees < 0
    magnitude = -rupees if negative else rupees
    paise = magnitude.scaleb(2, MONEY_CONTEXT).to_integral_value(rounding=ROUND_CEILING)
    return Paise(-int(paise) if negative else int(paise))


def size_round_down(contracts: Decimal) -> int:
    """Contracts, rounded **down** — towards zero, never away from it.

    A size that rounded up would risk more than the rupees he named. Below one
    contract this returns 0, which the risk engine reports as ``BELOW_MIN_SIZE``
    rather than sending a trade nobody asked for.
    """
    _require_decimal(contracts, "contracts")
    return int(contracts.to_integral_value(rounding=ROUND_DOWN))


def loss_paise_round_up(rupees: Decimal) -> Paise:
    """A loss in rupees to paise, rounded **up** to the whole rupee.

    The magnitude always grows, whichever side of zero the figure is carried on,
    because a loss shown smaller than it is, is the one rounding error that can
    cost him money.
    """
    _require_decimal(rupees, "rupees")
    negative = rupees < 0
    magnitude = -rupees if negative else rupees
    whole = magnitude.to_integral_value(rounding=ROUND_CEILING)
    paise = int(whole) * PAISE_PER_RUPEE
    return Paise(-paise if negative else paise)


def add(*amounts: Paise) -> Paise:
    """Integer addition, named so the money path never reaches for ``sum``."""
    return Paise(sum(int(amount) for amount in amounts))


def bps_of(amount: Paise, bps: int) -> Paise:
    """``bps`` basis points of ``amount``, rounded towards zero.

    Every limit in ``risk_limits`` is a basis-point figure against a budget:
    2% per trade, 5% daily, 15% total. Rounding towards zero means a limit is
    never silently widened by a fraction of a paise.
    """
    product = int(amount) * int(bps)
    magnitude = abs(product) // 10_000
    return Paise(-magnitude if product < 0 else magnitude)


def _group_indian(digits: str) -> str:
    """Lakh/crore grouping: the last three digits, then pairs.

    Done by hand rather than with ``locale``, which depends on what the host
    has installed, or ``babel``, which is a dependency for one function.
    """
    if len(digits) <= 3:
        return digits
    head, tail = digits[:-3], digits[-3:]
    pairs = []
    while len(head) > 2:
        pairs.append(head[-2:])
        head = head[:-2]
    if head:
        pairs.append(head)
    return ",".join(reversed(pairs)) + "," + tail


def format_paise(paise: Paise, *, whole: bool = False) -> str:
    """``₹1,23,456.78`` — how Python renders rupees for push, email and WhatsApp.

    The web app has its own formatter in ``apps/web/lib/money.ts``; this one is
    for the text the notifier sends. Integer arithmetic throughout, so the
    figure is exact at any size.
    """
    value = int(paise)
    negative = value < 0
    magnitude = -value if negative else value

    if whole:
        rupees, remainder = divmod(magnitude, PAISE_PER_RUPEE)
        if remainder * 2 >= PAISE_PER_RUPEE:
            rupees += 1
        body = f"{_RUPEE}{_group_indian(str(rupees))}"
    else:
        rupees, remainder = divmod(magnitude, PAISE_PER_RUPEE)
        body = f"{_RUPEE}{_group_indian(str(rupees))}.{remainder:02d}"

    return f"-{body}" if negative else body
