"""One position's running result, which is the row ``positions`` holds.

RECONCILE item 6c. Module 6's net-result figure reads
``positions.exit_price``, ``fees_paise``, ``gst_paise``, ``funding_paise`` and
``exit_reason``. 0023 added them, every cost column ``not null default 0`` and
``CHECK (>= 0)``, and nothing wrote them — so the daily summary and the trades
CSV showed gross.

``net = realised_paise - fees_paise - gst_paise - funding_paise``. That shape
is why the signs here matter more than they look:

- **the three cost columns hold magnitudes.** A fee is money gone, and a fee
  stored negative would be subtracted from the loss and read as income.
- **``realised_paise`` is signed**, because a trade can go either way.
- **funding goes both ways and its column cannot.** Being paid funding is a
  credit on the wallet, so it reduces what the trade cost: a credit nets off
  against charges already accrued and the column floors at zero rather than
  going negative. The wallet keeps the full signed truth in ``paper_ledger``;
  this column answers "what did holding it cost", which is never less than
  nothing.

Pure: a fill and a contract value in, a tally out. No connection, no clock, no
venue — :class:`~fortitude_engine.orders.persistence.PostgresJournal` persists
it and :meth:`fortitude_engine.orders.engine.OrderEngine.ingest_fills` feeds it.
That split is what lets a partial close, an average-down and a liquidation be
ordinary unit tests.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Final, Literal
from uuid import UUID

from fortitude_core.money import MONEY_CONTEXT, Paise, add
from fortitude_engine.contracts import DEFAULT_MARGIN_MODE, MarginMode, usd_to_paise
from fortitude_engine.venues import Liquidity, OrderRole, Side, VenueFill

__all__ = ["ExitReason", "TradeResult", "exit_reason_for", "net_result_paise"]


def net_result_paise(*, realised: int, fees: int, gst: int, funding: int) -> int:
    """What a trade gave: the price move less every fee, its GST and the funding paid.

    The one formula for "the result" a trader is shown: the close preview, the
    close reply, the close-all figure and the why page's final result all call
    it, so they cannot disagree. Each fee is counted once - the entry's when it
    filled, the exit's when it fills - and ``realised`` is the gross price move.
    """
    return int(realised) - int(fees) - int(gst) - int(funding)


ExitReason = Literal["stop", "target", "manual", "stop_button", "forced", "reset", "strategy"]
"""``positions_exit_reason_check`` (0023, 0042), verbatim."""

_ZERO: Final = Paise(0)


def exit_reason_for(
    *,
    role: OrderRole,
    cause: str,
    liquidity: Liquidity,
) -> ExitReason:
    """Why the position closed, from the leg that closed it.

    ``forced`` wins over everything: a liquidation is a forced close at the
    liquidation price rather than a stop that happened to fill, and K2 counts
    one as **two** stop-outs — so filing it as an ordinary stop would under-count
    the revenge guard as well as mis-labelling the trade.

    ``close`` is used by two callers with different meanings — the STOP handler's
    close-all and the reconciler closing a position it could not protect — so
    ``OrderRecord.cause`` is what tells them apart. 0023 keeps ``stop_button``
    separate on purpose: a trader who pressed the button and a position the
    machine closed for him are not the same outcome.
    """
    if liquidity == "forced":
        return "forced"
    if role in ("stop", "protective_stop"):
        return "stop"
    if role == "target":
        return "target"
    if cause == "stop_all":
        return "stop_button"
    if cause == "rule":
        return "strategy"  # its own exit rule closed it, not the trader
    return "manual"


def _require_decimal(value: object, what: str) -> Decimal:
    """R10 at the boundary, not only in the repo-wide lint."""
    if not isinstance(value, Decimal):
        raise TypeError(
            f"{what} must be a Decimal, not {type(value).__name__}; a float cannot "
            "hold a contract value exactly and this feeds a rupee figure"
        )
    return value


@dataclass
class TradeResult:
    """One open-to-closed position, as ``positions`` records it.

    Mutable on purpose — it is accumulated fill by fill — and never shared: one
    instance per ``(user, instrument)`` while the position is open, replaced by
    a fresh one when the next position opens.
    """

    user_id: UUID
    instrument_id: UUID

    size_contracts: int = 0
    """Signed. Negative is short, zero is closed — the column's own convention."""

    avg_entry: Decimal | None = None
    peak_contracts: int = 0
    leverage: Decimal | None = None
    margin_mode: MarginMode = DEFAULT_MARGIN_MODE

    realised_paise: Paise = _ZERO
    fees_paise: Paise = _ZERO
    gst_paise: Paise = _ZERO
    funding_paise: Paise = _ZERO

    opened_at: datetime | None = None
    closed_at: datetime | None = None
    exit_price: Decimal | None = None
    exit_reason: ExitReason | None = None

    owner_kind: Literal["manual", "strategy_run", "agent"] = "manual"
    owner_id: UUID | None = None
    protecting_bracket_id: UUID | None = None
    protected: bool = False
    is_foreign: bool = False

    seen_fills: set[str] = field(default_factory=set)
    """Fill ids already applied. O4: the stream and the reconcile both deliver
    the same fill, and counting a fee twice is money."""

    @property
    def is_open(self) -> bool:
        return self.size_contracts != 0

    @property
    def net_paise(self) -> Paise:
        """What Module 6 shows: the result after everything it cost."""
        return Paise(
            net_result_paise(
                realised=int(self.realised_paise),
                fees=int(self.fees_paise),
                gst=int(self.gst_paise),
                funding=int(self.funding_paise),
            )
        )

    def apply_funding(self, amount_paise: Paise) -> None:
        """One funding settlement. Negative means he paid.

        Nets against what has already accrued and floors at zero, because
        ``positions.funding_paise`` is ``CHECK (>= 0)`` and holds a cost.
        """
        cost = int(self.funding_paise) - int(amount_paise)
        self.funding_paise = Paise(max(0, cost))

    def apply_fill(
        self,
        fill: VenueFill,
        *,
        side: Side,
        role: OrderRole,
        cause: str,
        contract_value: Decimal,
    ) -> bool:
        """Fold one fill in. Returns ``False`` if it had already been applied.

        ``side`` is the **filling order's** side, not the position's: a long
        position is closed by a short order.
        """
        value = _require_decimal(contract_value, "contract_value")
        if fill.instrument_id != self.instrument_id:
            raise ValueError(
                f"fill {fill.venue_fill_id} is for instrument {fill.instrument_id}, "
                f"and this result is {self.instrument_id}; a position's costs may "
                "not be charged against another instrument"
            )
        if fill.venue_fill_id in self.seen_fills:
            return False
        self.seen_fills.add(fill.venue_fill_id)

        self.fees_paise = Paise(int(self.fees_paise) + abs(int(fill.fee_paise)))
        self.gst_paise = Paise(int(self.gst_paise) + abs(int(fill.gst_paise)))

        delta = fill.size_contracts if side == "long" else -fill.size_contracts
        held = self.size_contracts

        if held == 0:
            self.size_contracts = delta
            self.avg_entry = fill.price
            self.opened_at = self.opened_at or fill.ts
            self.closed_at = None
            self.exit_price = None
            self.exit_reason = None
        elif (held > 0) == (delta > 0):
            total = abs(held) + abs(delta)
            assert self.avg_entry is not None
            self.avg_entry = MONEY_CONTEXT.divide(
                MONEY_CONTEXT.multiply(self.avg_entry, Decimal(abs(held)))
                + MONEY_CONTEXT.multiply(fill.price, Decimal(abs(delta))),
                Decimal(total),
            )
            self.size_contracts = held + delta
        else:
            self._realise(fill, held=held, delta=delta, contract_value=value)
            self.size_contracts = held + delta
            if self.size_contracts != 0 and abs(delta) > abs(held):
                # Flipped through flat: what is left is a new position the other
                # way, at this fill's price.
                self.avg_entry = fill.price

        self.peak_contracts = max(self.peak_contracts, abs(self.size_contracts))

        if self.size_contracts == 0:
            self.closed_at = fill.ts
            self.exit_price = fill.price
            self.exit_reason = exit_reason_for(role=role, cause=cause, liquidity=fill.liquidity)
            self.protected = False
        return True

    def _realise(self, fill: VenueFill, *, held: int, delta: int, contract_value: Decimal) -> None:
        """Book the P&L on the contracts this fill actually closed.

        The same formula and the same rounding as the paper venue's own ledger
        credit (``PaperVenue._apply_to_position``), against the same frozen
        ``fx_rate`` from the fill — so the figure here and the rupees in
        ``paper_ledger`` are the same number rather than two roundings of it.
        """
        assert self.avg_entry is not None
        closing = min(abs(held), abs(delta))
        direction = Decimal(1) if held > 0 else Decimal(-1)
        pnl_usd = MONEY_CONTEXT.multiply(
            (fill.price - self.avg_entry) * direction,
            MONEY_CONTEXT.multiply(contract_value, Decimal(closing)),
        )
        self.realised_paise = add(self.realised_paise, usd_to_paise(pnl_usd, fx_rate=fill.fx_rate))

    def close_for_reset(self, *, at: datetime, mark: Decimal) -> None:
        """A paper-account reset closing the position out.

        0023: ``reset`` is not a trading outcome and the bake-off excludes it.
        It is stated rather than inferred, because a reset that filed itself as
        a manual close would look like a trader who gave up on a trade.
        """
        _require_decimal(mark, "mark")
        self.size_contracts = 0
        self.closed_at = at
        self.exit_price = mark
        self.exit_reason = "reset"
        self.protected = False
