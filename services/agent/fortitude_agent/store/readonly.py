"""``ReadOnlyData`` for the model's six tools, built from the read ports.

Every method here is a ``get_*`` and returns plain code-computed data. This class
holds the ports, not a connection: it cannot run a statement of its own, so the
tool surface cannot grow into a way to query the database. Adding a method to
``ReadOnlyData`` (tools.py) is the only way to widen it, and a test pins that set
at six.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from fortitude_agent.domain import BETA_INSTRUMENTS, EVENT_TYPES
from fortitude_agent.ports import AccountView, Clock, WorldView
from fortitude_agent.proposals import name_of
from fortitude_agent.store.market import PgMarketView


class PortsReadOnlyData:
    def __init__(
        self,
        market: PgMarketView,
        account: AccountView,
        world: WorldView,
        user_id: str,
        clock: Clock,
    ) -> None:
        self._m, self._a, self._w, self._user, self._clock = market, account, world, user_id, clock

    def get_prices(self, symbols: list[str]) -> dict[str, Any]:
        now = self._clock.now()
        return {
            s: {
                "price": f"{t.price.normalize():f}",
                "age_seconds": int((now - t.ts).total_seconds()),
            }
            for s, t in self._m.latest_prices(symbols).items()
        }

    def get_candles(self, symbol: str, limit: int) -> list[dict[str, Any]]:
        return list(self._m.candles(symbol, limit))

    def get_positions(self) -> list[dict[str, Any]]:
        return [
            {
                "instrument": p.instrument,
                "side": p.side,
                "size": p.size,
                "notional_paise": p.notional_paise,
                "margin_paise": p.margin_paise,
                "owner": p.owner_kind,
            }
            for p in self._a.positions(self._user)
        ]

    def get_catalogue(self) -> list[dict[str, Any]]:
        return [{"symbol": s, "name": name_of(s)} for s in BETA_INSTRUMENTS]

    def get_calendar(self, days: int) -> list[dict[str, Any]]:
        now = self._clock.now()
        events = self._w.upcoming_events(list(EVENT_TYPES), now, now + timedelta(days=days))
        return [
            {
                "kind": e.kind,
                "at": e.ts.isoformat(),
                "instruments": list(e.instruments),
                "title": e.title,
            }
            for e in events
        ]

    def get_headlines(self, symbol: str, limit: int) -> list[dict[str, Any]]:
        return [{"text": h.text, "source": h.source} for h in self._w.headlines([symbol], limit)]
