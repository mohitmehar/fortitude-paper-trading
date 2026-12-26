"""The one write to his account limits: a new, tighter version (K1).

Mixed into ``UserTx``. The engine reads the newest ``scope = 'account'`` row of
``risk_limits`` at every card build and again just before an order goes out
(``TradeService._account``), so a new version takes effect on the next check
with nothing to refresh.

There is no UPDATE here and no method that takes another user's id. A version
is never edited; the next one supersedes it. The database's CHECKs hold the
ceilings even if this code were wrong (0010).
"""

from __future__ import annotations

from datetime import datetime
from typing import Protocol

from fortitude_api.store_trader import RiskLimitRow

__all__ = ["UserLimitsWrite"]


class UserLimitsWrite(Protocol):
    async def lock_account_limits(self) -> None:
        """Hold his limits for the rest of this transaction.

        Two tightens at once would otherwise both read version n and both write
        n + 1; the second must see the first's row.
        """
        ...

    async def insert_account_limits(self, row: RiskLimitRow, *, now: datetime) -> int:
        """Write ``row`` as his newest account version. Returns the version number."""
        ...
