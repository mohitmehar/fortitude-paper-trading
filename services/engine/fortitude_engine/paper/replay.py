"""The replay harness (L3, PRD test 7).

A pack is recorded market data — books, marks, funding rates, product specs —
with timestamps. A scenario is a list of orders at times. The runner replays the
pack through **the real paper venue** on a virtual clock and the test compares
the result with an independently written oracle.

Three properties make it worth having:

**Determinism.** The clock is virtual and the only input is the pack, so the
same pack and scenario produce byte-identical output. A test that is
occasionally right is not a test of a fill engine.

**A separate oracle.** The book walk and the fee sum are written again, by hand,
in the tests. If both sides were this code the test would only prove the code
agrees with itself.

**An honest bar.** There is no venue account, so there are no real fills to
compare against. "Matches Delta" means "matches Delta's documented rules and the
recorded data", and :func:`fortitude_engine.paper.behaviour.fidelity_report`
says so in as many words and lists every rule still to confirm.

The pack format is NDJSON (one event per line, in time order) so a pack can be
read with a loop and diffed as text. ``scripts/record_fixtures.py`` would write
them from Module 1's stream tap; nothing here reaches the network, and a pack
built in memory is enough for CI.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, Final, Literal
from uuid import UUID

from fortitude_core.money import Paise
from fortitude_engine.contracts import InstrumentSpec
from fortitude_engine.paper.book import BookLevel, OrderBookSnapshot
from fortitude_engine.paper.venue import PaperVenue
from fortitude_engine.venues import OrderRequest, VenueFill

ZERO_PAISE: Final = Paise(0)
"""Zero, as a name. A dataclass default may not be a call (ruff RUF009), and
``Paise`` is a NewType, so this is the same int with the type attached."""

__all__ = [
    "PackEvent",
    "ReplayFeed",
    "ReplayResult",
    "Scenario",
    "ScenarioStep",
    "load_pack",
    "replay",
]


@dataclass(frozen=True, slots=True)
class PackEvent:
    """One recorded market event, at the instant it was recorded."""

    at: datetime
    kind: Literal["book", "mark", "funding", "fx"]
    instrument_id: UUID | None
    body: dict[str, Any]


@dataclass(frozen=True, slots=True)
class ScenarioStep:
    """An order the scenario places at ``at``."""

    at: datetime
    request: OrderRequest


@dataclass(frozen=True, slots=True)
class Scenario:
    """What to do while the pack plays, and what the account started with."""

    opening_balance_paise: Paise
    steps: Sequence[ScenarioStep] = ()


@dataclass
class ReplayResult:
    """Everything the run produced, in time order, for comparison."""

    fills: list[VenueFill] = field(default_factory=list)
    rejections: list[tuple[str, str]] = field(default_factory=list)
    events: list[tuple[str, str]] = field(default_factory=list)
    balance_paise: Paise = ZERO_PAISE
    equity_paise: Paise = ZERO_PAISE
    funding_paise: Paise = ZERO_PAISE

    def digest(self) -> str:
        """A stable text rendering, so two runs can be compared as strings."""
        return json.dumps(
            {
                "fills": [
                    [
                        fill.client_order_id,
                        str(fill.price),
                        fill.size_contracts,
                        fill.liquidity,
                        int(fill.fee_paise),
                        int(fill.gst_paise),
                    ]
                    for fill in self.fills
                ],
                "rejections": self.rejections,
                "balance_paise": int(self.balance_paise),
                "equity_paise": int(self.equity_paise),
                "funding_paise": int(self.funding_paise),
            },
            sort_keys=True,
            separators=(",", ":"),
        )


class ReplayFeed:
    """A feed whose "now" is whatever the replay has fed it so far.

    It satisfies the same four methods the paper venue asks of Module 1's
    stream, so the venue under test is the real one and not a variant.
    """

    def __init__(self, *, fx_rate: Decimal = Decimal("84")) -> None:
        self.books: dict[UUID, OrderBookSnapshot] = {}
        self.marks: dict[UUID, tuple[Decimal, datetime]] = {}
        self.rates: dict[UUID, Decimal] = {}
        self.fx_rate: Decimal | None = fx_rate

    def apply(self, event: PackEvent) -> None:
        if event.kind == "book" and event.instrument_id is not None:
            self.books[event.instrument_id] = OrderBookSnapshot(
                bids=tuple(
                    BookLevel(Decimal(price), int(size)) for price, size in event.body["bids"]
                ),
                asks=tuple(
                    BookLevel(Decimal(price), int(size)) for price, size in event.body["asks"]
                ),
                at=event.at,
            )
        elif event.kind == "mark" and event.instrument_id is not None:
            self.marks[event.instrument_id] = (Decimal(event.body["mark"]), event.at)
        elif event.kind == "funding" and event.instrument_id is not None:
            self.rates[event.instrument_id] = Decimal(event.body["rate"])
        elif event.kind == "fx":
            self.fx_rate = Decimal(event.body["usd_inr"])

    def order_book(self, instrument_id: UUID) -> OrderBookSnapshot | None:
        return self.books.get(instrument_id)

    def mark(self, instrument_id: UUID) -> tuple[Decimal, datetime] | None:
        return self.marks.get(instrument_id)

    def funding_rate(self, instrument_id: UUID) -> Decimal | None:
        return self.rates.get(instrument_id)

    def usd_inr(self) -> Decimal | None:
        return self.fx_rate


class _VirtualClock:
    """The pack's own time. Nothing in a replay ever asks the wall clock."""

    def __init__(self, start: datetime) -> None:
        self.now = start

    def utc_now(self) -> datetime:
        return self.now


async def replay(
    *,
    pack: Iterable[PackEvent],
    scenario: Scenario,
    specs: dict[UUID, InstrumentSpec],
    user_id: UUID,
) -> ReplayResult:
    """Play the pack through the real paper venue and return what happened."""
    events = sorted(pack, key=lambda event: (event.at, event.kind))
    if not events:
        raise ValueError("an empty pack replays nothing; the scenario would be untested")

    clock = _VirtualClock(events[0].at)
    feed = ReplayFeed()
    venue = PaperVenue(user_id=user_id, feed=feed, clock=clock, specs=specs)

    pending = sorted(scenario.steps, key=lambda step: step.at)
    result = ReplayResult()
    opened = False

    for event in events:
        clock.now = event.at
        feed.apply(event)

        if not opened:
            venue.open_account(scenario.opening_balance_paise)
            opened = True

        while pending and pending[0].at <= event.at:
            step = pending.pop(0)
            clock.now = step.at
            ack = await venue.place_order(step.request)
            if not ack.accepted and ack.reason is not None:
                result.rejections.append((ack.client_order_id, ack.reason))
            clock.now = event.at

        await venue.poll()

    result.fills = list(await venue.fills_since(events[0].at))
    wallet = await venue.wallet()
    result.balance_paise = wallet.balance_paise
    result.equity_paise = wallet.equity_paise
    result.funding_paise = Paise(
        sum(int(charge.amount_paise) for charge in venue.funding_charges())
    )
    result.events = [
        (event.name, str(event.props.get("order", ""))) for event in venue.drain_events()
    ]
    return result


def load_pack(path: Path, *, instruments: dict[str, UUID]) -> Iterator[PackEvent]:
    """Read an NDJSON pack from disk.

    ``instruments`` maps the pack's symbols to this run's instrument ids, so a
    recorded pack is not tied to one database's uuids.
    """
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            if not line.strip():
                continue
            row = json.loads(line)
            symbol = row.get("symbol")
            yield PackEvent(
                at=datetime.fromisoformat(row["at"]),
                kind=row["kind"],
                instrument_id=instruments.get(symbol) if symbol else None,
                body=row.get("body", {}),
            )
