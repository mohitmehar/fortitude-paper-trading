"""``MarketView`` over the reference tables the agent role may read.

Prices, candles, instruments, funding and the NYSE calendar are the same for
everyone, so no user scope is set. Everything returned is a number computed from
rows the venue adapter wrote; nothing here touches a table that holds model
output.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from fortitude_agent.config import AgentConfig
from fortitude_agent.domain import InstrumentSpec, PastMove, PriceTick
from fortitude_agent.ports import Clock
from fortitude_agent.store.db import AgentDb
from fortitude_core.market_hours import calendar_from_rows, market_status

_DEFAULT_DAILY_MOVE = Decimal("0.01")

# Symbols are shared across 'testnet' and 'live' rows; the live one wins.
_PICK = (
    "(select id from instruments where symbol = %s and listed order by (env = 'live') desc limit 1)"
)

_PRICES = """
select distinct on (i.symbol) i.symbol, coalesce(p.mark, p.last) as price, p.ts
  from prices_latest p
  join instruments i on i.id = p.instrument_id
 where i.symbol = any(%s) and i.listed and coalesce(p.mark, p.last) is not null
 order by i.symbol, (i.env = 'live') desc, p.ts desc
"""

_SPEC = """
select i.symbol, i.contract_value, i.min_size_contracts,
       (select rate from fx_rates where pair = 'USDINR' order by ts desc limit 1) as usdinr,
       (select f.rate from funding_rates f where f.instrument_id = i.id
         order by f.ts desc limit 1) as funding_rate,
       (select f.interval_hours from funding_rates f where f.instrument_id = i.id
         order by f.ts desc limit 1) as funding_hours,
       (select avg(abs(d.change)) from (
          select c.close / nullif(lag(c.close) over (order by c.ts), 0) - 1 as change
            from candles c join series s on s.id = c.series_id
           where s.instrument_id = i.id and s.source = 'delta' and c.resolution = '1d'
           order by c.ts desc limit 21) d where d.change is not null) as typical_move
  from instruments i
 where i.id = (select id from instruments where symbol = %s and listed
                order by (env = 'live') desc limit 1)
"""

_PRICE_AGO = """
select c.close
  from candles c join series s on s.id = c.series_id
 where s.instrument_id = (select id from instruments where symbol = %s and listed
                           order by (env = 'live') desc limit 1)
   and s.source = 'delta' and c.resolution = '1m' and c.ts <= %s
 order by c.ts desc limit 1
"""

# For each past event: the first 15-minute candle at or after it, and the last
# one inside the window; the move is close over open. Only events with candles at
# both ends count.
_PAST_MOVES = """
select e.id::text as event_id, e.ts as event_ts, (c1.close / c0.open - 1) as move
  from calendar_events e
  cross join lateral (
        select c.ts, c.open from candles c join series s on s.id = c.series_id
         where s.instrument_id = (select id from instruments where symbol = %s and listed
                                   order by (env = 'live') desc limit 1)
           and s.source = 'delta' and c.resolution = '15m' and c.ts >= e.ts
         order by c.ts limit 1) c0
  cross join lateral (
        select c.ts, c.close from candles c join series s on s.id = c.series_id
         where s.instrument_id = (select id from instruments where symbol = %s and listed
                                   order by (env = 'live') desc limit 1)
           and s.source = 'delta' and c.resolution = '15m'
           and c.ts <= e.ts + make_interval(mins => %s)
         order by c.ts desc limit 1) c1
 where e.kind = %s and e.ts < %s and %s = any(e.instruments)
   and c1.ts > c0.ts and c0.open > 0
 order by e.ts desc
 limit %s
"""

_CANDLES = """
select c.ts, c.open, c.high, c.low, c.close
  from candles c join series s on s.id = c.series_id
 where s.instrument_id = (select id from instruments where symbol = %s and listed
                           order by (env = 'live') desc limit 1)
   and s.source = 'delta' and c.resolution = '15m'
 order by c.ts desc
 limit %s
"""

_HOLIDAYS = "select date, kind, close_time_local from market_holidays where market = 'NYSE'"


def db_kind(kind: str) -> str:
    """The agent says EARNINGS; ``calendar_events.kind`` says ``earnings``."""
    return "earnings" if kind == "EARNINGS" else kind


def domain_kind(kind: str) -> str:
    return "EARNINGS" if kind == "earnings" else kind


class PgMarketView:
    def __init__(self, db: AgentDb, clock: Clock, cfg: AgentConfig) -> None:
        self._db, self._clock, self._cfg = db, clock, cfg

    def latest_prices(self, symbols: list[str]) -> dict[str, PriceTick]:
        rows = self._db.all(_PRICES, (symbols,))
        return {r["symbol"]: PriceTick(r["symbol"], Decimal(r["price"]), r["ts"]) for r in rows}

    def instrument_spec(self, symbol: str) -> InstrumentSpec:
        row = self._db.one(_SPEC, (symbol,))
        if row is None:
            raise KeyError(symbol)
        if row["usdinr"] is None:
            # Rule 1 and the fx table's own comment: no rate, no rupee figure.
            raise KeyError(f"{symbol}: no USDINR rate")
        return InstrumentSpec(
            symbol=symbol,
            rupees_per_unit=Decimal(row["contract_value"]) * Decimal(row["usdinr"]),
            min_size=int(row["min_size_contracts"]),
            typical_daily_move_pct=(
                Decimal(row["typical_move"])
                if row["typical_move"] is not None
                else _DEFAULT_DAILY_MOVE
            ),
            funding_rate_per_interval=(
                Decimal(row["funding_rate"]) if row["funding_rate"] is not None else None
            ),
            funding_interval_hours=int(row["funding_hours"] or 8),
        )

    def price_15m_ago(self, symbol: str) -> Decimal | None:
        row = self._db.one(_PRICE_AGO, (symbol, self._clock.now() - timedelta(minutes=15)))
        return Decimal(row["close"]) if row else None

    def past_moves(self, event_kind: str, symbol: str, limit: int) -> list[PastMove]:
        rows = self._db.all(
            _PAST_MOVES,
            (
                symbol,
                symbol,
                self._cfg.move_window_minutes,
                db_kind(event_kind),
                self._clock.now(),
                symbol,
                limit,
            ),
        )
        # Oldest first, as the in-memory view returns them.
        return [PastMove(r["event_id"], r["event_ts"], Decimal(r["move"])) for r in reversed(rows)]

    def us_market_open(self) -> bool:
        rows = self._db.all(_HOLIDAYS)
        calendar = calendar_from_rows((r["date"], r["kind"], r["close_time_local"]) for r in rows)
        return market_status("us_equity", self._clock.now(), calendar).open

    def candles(self, symbol: str, limit: int) -> list[dict[str, str]]:
        """The last ``limit`` 15-minute candles, oldest first. For the read-only candle tool."""
        rows = self._db.all(_CANDLES, (symbol, limit))
        return [
            {
                "ts": r["ts"].isoformat(),
                "open": str(r["open"]),
                "high": str(r["high"]),
                "low": str(r["low"]),
                "close": str(r["close"]),
            }
            for r in reversed(rows)
        ]
