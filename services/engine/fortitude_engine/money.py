"""Money.

The engine owns the ledger. Every amount here is a `Decimal` - exact for the
decimal fractions that prices, fees and funding rates are written in, and
unbounded, which matters because a perp notional scaled to eight decimal places
passes what a 64-bit integer or a JavaScript number can hold exactly.

This replaces the integer-paise model the equity build used. Paise worked when
every amount was rupees to two places; a platform quoting BTC to eight and
alt-coins to more needs a representation that does not pick a scale in advance.

Floats never appear. `Decimal("0.1") + Decimal("0.2")` is exactly
`Decimal("0.3")`; the float version is not, and a ledger that drifts cannot be
reconciled against a venue statement.
"""

from __future__ import annotations

from decimal import ROUND_DOWN, ROUND_HALF_UP, Decimal, InvalidOperation
from enum import StrEnum


class Currency(StrEnum):
    USDT = "USDT"
    USDC = "USDC"
    INR = "INR"
    BTC = "BTC"
    ETH = "ETH"


#: Decimal places each currency settles to.
CURRENCY_PRECISION: dict[Currency, int] = {
    Currency.USDT: 8,
    Currency.USDC: 8,
    Currency.INR: 2,
    Currency.BTC: 8,
    Currency.ETH: 18,
}

#: Places used when showing a figure to a person, which is not the same thing.
DISPLAY_PRECISION: dict[Currency, int] = {
    Currency.USDT: 2,
    Currency.USDC: 2,
    Currency.INR: 2,
    Currency.BTC: 8,
    Currency.ETH: 6,
}

ZERO = Decimal(0)


def money(value: Decimal | int | str) -> Decimal:
    """Parse an amount. Rejects anything that is not an exact decimal.

    Takes strings rather than floats on purpose: `Decimal(0.1)` captures the
    float's error and carries it forever, while `Decimal("0.1")` does not.
    """
    if isinstance(value, float):  # pragma: no cover - guarded by typing too
        raise TypeError(
            "Refusing to build money from a float; pass a string or Decimal so the value is exact."
        )
    try:
        return Decimal(value)
    except InvalidOperation as error:
        raise ValueError(f"Not a valid decimal amount: {value!r}") from error


def quantize(amount: Decimal, currency: Currency) -> Decimal:
    """Round to the currency's settlement precision, half up."""
    places = Decimal(1).scaleb(-CURRENCY_PRECISION[currency])
    return amount.quantize(places, rounding=ROUND_HALF_UP)


def quantize_to_step(amount: Decimal, step: Decimal) -> Decimal:
    """Round a quantity DOWN to a valid step size.

    Down, not nearest: rounding a position size up would ask the venue for more
    than the trader's margin covers, and the order is simply rejected.
    """
    if step <= 0:
        raise ValueError("step must be positive")
    return (amount / step).to_integral_value(rounding=ROUND_DOWN) * step


def round_to_tick(price: Decimal, tick: Decimal) -> Decimal:
    """Round a price to the nearest valid tick, so we never send an invalid order."""
    if tick <= 0:
        raise ValueError("tick must be positive")
    return (price / tick).to_integral_value(rounding=ROUND_HALF_UP) * tick


def basis_points(amount: Decimal, bps: Decimal | int | str) -> Decimal:
    """`bps` basis points of an amount. 100 bps = 1%."""
    return amount * money(bps) / Decimal(10_000)


def percent(amount: Decimal, pct: Decimal | int | str) -> Decimal:
    """`pct` percent of an amount."""
    return amount * money(pct) / Decimal(100)


def _group_indian(digits: str) -> str:
    """Last three digits, then pairs: 12345678 -> 1,23,45,678."""
    if len(digits) <= 3:
        return digits
    head, tail = digits[:-3], digits[-3:]
    parts: list[str] = []
    while len(head) > 2:
        parts.insert(0, head[-2:])
        head = head[:-2]
    if head:
        parts.insert(0, head)
    return ",".join([*parts, tail])


def format_money(amount: Decimal, currency: Currency, places: int | None = None) -> str:
    """A readable figure, for logs and reports. The web app has its own formatter."""
    digits = DISPLAY_PRECISION[currency] if places is None else places
    rounded = amount.quantize(Decimal(1).scaleb(-digits), rounding=ROUND_HALF_UP)

    sign = "-" if rounded < 0 else ""
    whole, _, frac = format(abs(rounded), "f").partition(".")
    frac = frac.ljust(digits, "0")[:digits]

    if currency is Currency.INR:
        body = _group_indian(whole)
        return f"{sign}₹{body}.{frac}" if digits else f"{sign}₹{body}"

    body = f"{int(whole):,}"
    tail = f".{frac}" if digits else ""
    return f"{sign}{body}{tail} {currency.value}"


def format_rate(rate: Decimal) -> str:
    """A funding rate needs four decimals; at two it reads as zero."""
    pct = rate * 100
    sign = "+" if pct > 0 else ""
    return f"{sign}{pct.quantize(Decimal('0.0001'), rounding=ROUND_HALF_UP)}%"
