# 0012. The engine owns the paper venue; the api reaches it over loopback

Date: 2026-11-27

## Status

Accepted.

## Context

`TradeService` (`services/engine/fortitude_engine/trading/service.py`) is the
paper venue, the order engine and the account. Until now it ran in two
processes at once. The api built one for its routes and polled every exposed
trader every 5 s; the engine built another for its stop watcher (2 s) and its
reconciler (10 s). Three loops advanced the same stops. A Postgres advisory lock
per trader kept them from filling a stop twice, but the process that lost each
race found its in-memory copy stale and rebuilt it by replaying the trader's
whole `paper_ledger`, which grows with every fee and funding row. On top of
that, `GET /v1/positions` and `GET /v1/paper-account` advanced the venue under
the lock and could read the live order book (3 s timeout) while holding a
database connection, on every Positions open and every 30 s balance poll.
(System review, 27 Nov 2026, findings 3, 4 and 8.)

## Decision

1. **One owner.** The engine process holds the only long-lived `TradeService`
   sessions. It serves `POST /internal/trade/<method>` on 127.0.0.1:9101
   (`fortitude_engine/trading/bridge.py`), for the methods in `BRIDGED`: cards,
   the leverage ladder, orders, the balance, positions, STOP and resume, every
   close, stop moves and previews, cancels and the practice reset. Arguments are
   decoded with the method's own type hints and an unknown one is refused.
   Results and refusals cross as JSON through `trading/wire.py` (Decimals as
   strings, aware times, ids as strings).
2. **A shared secret.** Every bridge call carries `ENGINE_BRIDGE_TOKEN` (at least
   32 characters), exclusive to the api and the engine. The agent process, which holds the model key,
   never has it, so it cannot reach an order over loopback (rule 3). The api's
   client refuses a non-loopback URL.
3. **The api keeps plain reads.** Instruments, candles, stop odds, the order list
   and the STOP state need no session and stay in the api on `fortitude_app`, so
   row-level security still scopes them. `EngineTrading`
   (`services/api/fortitude_api/engine_trading.py`) is the api's `TradingPort`.
4. **Reads advance nothing.** `positions()` and `account()` no longer call
   `_advance` or the live book. The stop watcher advances every exposed trader
   every 2 s, so what they read is at most one beat old. A trader with nothing
   open is answered from the ledger alone.
5. **Exits never wait on the engine (rule 11).** If the connection to the engine
   is refused, entries fail closed with the usual sentence, and exits (STOP,
   closes, cancels, stop moves and their previews) plus the balance and positions
   run on the api's in-process service, under the same advisory lock, and the
   session is dropped when the call ends. A call that may have reached the engine
   (a timeout after sending, a 5xx) is never run a second time.
6. **Standby watcher.** The api's 5 s loop now only checks the engine's
   `/healthz`. After three misses (about 15 s) it advances exposed traders itself
   until the engine answers, then lets go of every session it built.
7. **Production requires it.** In `prod` the api refuses to start without
   `ENGINE_BRIDGE_TOKEN`, so the
   venue cannot quietly go back to two owners. Locally and in the browser suite,
   where no engine runs, the api runs the venue in-process as before.
8. **Idle sessions are let go.** A session with no position, no live entry and no
   use for 5 minutes (`SESSION_IDLE_SECONDS`, an Assumption) is evicted after a
   watcher pass and rebuilt from the ledger when next needed.

## Consequences

- A stop is advanced by one process, not three, and the rebuild ping-pong is gone.
- Every session call costs one loopback hop (well under a millisecond on the box).
- The engine's database pool now serves trade requests as well as its loops, so
  production gives it 4 + 4 (`DB_POOL_SIZE_ENGINE`, `DB_MAX_OVERFLOW_ENGINE`, an
  Assumption) against 2 + 3 for every other pool: 38 connections at most, under
  `max_connections` 50.
- An engine restart makes entries refuse for the few seconds it takes; exits and
  screens keep working through the fallback.
