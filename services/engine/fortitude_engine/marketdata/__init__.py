"""Market-data ingest: the thing that was feeding Fortitude nothing.

Spec 01's "Live market-data adapter" (O1) and the catalogue half of
"Instrument catalogue, rupee contract maths and market hours". Module 1 built
the adapter and the pure functions and left no job body; these are the bodies.

- :mod:`fortitude_engine.marketdata.ingest` - the six jobs and what each
  returns, including the feed state and staleness each run saw.
- :mod:`fortitude_engine.marketdata.store` - every row they write, built
  around a connection so a caller cannot write half a run.
- :mod:`fortitude_engine.marketdata.jobs` - each job packaged with its feed,
  its transaction and its interval, so ``services/worker`` can register one
  with a line and needs no adapter, no ``httpx`` and no SQL of its own.

The feed itself comes from ``fortitude_core.venues.factory.open_market_data``,
which is why none of this names a concrete adapter and why the
``concrete-adapters-are-private-to-the-seam`` contract is still whole.
"""

from fortitude_engine.marketdata.ingest import (
    BookIngest,
    CandleIngest,
    FundingIngest,
    FxIngest,
    MarketDataIngest,
    PriceIngest,
    SweepResult,
    SymbolFeed,
    SyncReport,
    spec_refusals,
)
from fortitude_engine.marketdata.jobs import JOBS, JobSpec, run_job, run_loop
from fortitude_engine.marketdata.store import MarketDataStore

__all__ = [
    "JOBS",
    "BookIngest",
    "CandleIngest",
    "FundingIngest",
    "FxIngest",
    "JobSpec",
    "MarketDataIngest",
    "MarketDataStore",
    "PriceIngest",
    "SweepResult",
    "SymbolFeed",
    "SyncReport",
    "run_job",
    "run_loop",
    "spec_refusals",
]
