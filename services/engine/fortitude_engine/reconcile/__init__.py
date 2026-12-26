"""The venue is the source of truth; this keeps us honest about it (O4).

Every 10 s, compare the venue's account snapshot with our rows: apply missed
fills, mark positions we did not open as foreign, and find missing stops. A
position without a stop gets one, or is closed, within 30 s.

The paper venue lives in our own process, so a crash stops the "exchange" too.
Its state is held in the database and its stops are evaluated on restart against
the first fresh prices, as a gap (D7, and spec O4 Discuss 1).
"""

from fortitude_engine.reconcile.reconciler import (
    RECONCILE_INTERVAL_SECONDS,
    UNPROTECTED_GRACE_SECONDS,
    Drift,
    DriftKind,
    Reconciler,
    ReconRun,
)

__all__ = [
    "RECONCILE_INTERVAL_SECONDS",
    "UNPROTECTED_GRACE_SECONDS",
    "Drift",
    "DriftKind",
    "ReconRun",
    "Reconciler",
]
