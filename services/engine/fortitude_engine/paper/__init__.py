"""The paper venue: simulated fills against the recorded live order book.

R14 and the ``.importlinter`` contract: this package never imports
``fortitude_engine.execution``, so a paper run cannot reach a real venue even by
mistake. In this beta there is nothing for it to reach — paper is the only
order-side implementation of the ``Venue`` protocol (CLAUDE.md, Venue adapter
seam).

``behaviour.py`` holds every venue rule as a named constant with a source note,
and :func:`fortitude_engine.paper.behaviour.fidelity_report` lists the ones
still to confirm.
"""

from fortitude_engine.paper.behaviour import fidelity_report, unconfirmed_rules
from fortitude_engine.paper.book import BookFill, BookLevel, OrderBookSnapshot, walk
from fortitude_engine.paper.replay import (
    PackEvent,
    ReplayFeed,
    ReplayResult,
    Scenario,
    ScenarioStep,
    load_pack,
    replay,
)
from fortitude_engine.paper.venue import FundingCharge, LedgerRow, PaperVenue, open_account

__all__ = [
    "BookFill",
    "BookLevel",
    "FundingCharge",
    "LedgerRow",
    "OrderBookSnapshot",
    "PackEvent",
    "PaperVenue",
    "ReplayFeed",
    "ReplayResult",
    "Scenario",
    "ScenarioStep",
    "fidelity_report",
    "load_pack",
    "open_account",
    "replay",
    "unconfirmed_rules",
    "walk",
]
