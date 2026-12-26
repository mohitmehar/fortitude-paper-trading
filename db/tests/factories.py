"""A valid row for every user table.

``db/tests/test_rls.py`` asserts that the set of tables carrying a ``user_id``
column is exactly the set of keys in :data:`FACTORIES`, so a table added in a
later milestone and forgotten here fails the suite. That assertion is the point
of this module: the cross-user isolation test is only as good as its coverage,
and a user table nobody can build a row for is a table nobody checked.

Two things worth knowing before reading on.

**Prerequisites are built as ``fortitude_system``.** The row under test is
inserted as whatever role the caller is acting as — that is the thing being
tested — but everything it needs to exist first (a user, an instrument, a trade
card) is seeded cross-user, the way the engine does it. See ``SEED_ROLE`` in
``conftest.py``.

**Every generated value is unique.** A module-level counter feeds the symbols,
emails, order ids and dates, so calling a factory twice never trips a unique
index and makes an RLS failure look like a key collision. Tables keyed on
``user_id`` alone — ``user_preferences`` and ``ai_costs`` —
cannot hold two rows for one user at all, which is why the isolation test
attempts its forbidden write for a *third* user rather than a second row for
the first.
"""

from __future__ import annotations

import itertools
from collections.abc import Callable, Mapping
from datetime import UTC, date, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import Connection, text

from db.tests.conftest import SEED_ROLE, as_role

_COUNTER = itertools.count(1)

EPOCH = datetime(2026, 1, 1, tzinfo=UTC)


# Tables this helper must not add `returning id` to.
#
# Either there is no `id` column, or — and this is the one that is easy to miss
# — the role doing the insert has INSERT and no SELECT. `RETURNING` reads the
# row back, so it needs SELECT on the columns it returns, and asking for it on
# `access_log` as `fortitude_system` fails with "permission denied for table"
# even though the insert itself is allowed. That is the append-only grant
# working exactly as handover 5.1 describes it.
_NO_RETURNING = frozenset(
    {
        # No id column.
        "user_preferences",
        "ai_costs",
        "guard_state",
        "instrument_owners",
        # Keyed on the user, or on the user and the thing described (0021,
        # 0023, 0024), so there is no surrogate id to hand back.
        "paper_accounts",
        "daily_summaries",
        "explainer_seen",
        "nudge_preferences",
        # Keyed on the run it describes (0042).
        "strategy_run_state",
        # Reference data keyed on what it describes, not on a surrogate id.
        "fx_rates",
        "orderbook_snapshots",
        # Insert-only for most roles.
        "access_log",
        "audit_events",
        "events",
        "jobs",
    }
)


def _insert(conn: Connection, table: str, values: Mapping[str, Any]) -> Any:
    columns = ", ".join(values)
    params = ", ".join(f":{name}" for name in values)
    statement = f"insert into {table} ({columns}) values ({params})"  # noqa: S608
    if table not in _NO_RETURNING:
        statement += " returning id"
        return conn.execute(text(statement), dict(values)).scalar()
    conn.execute(text(statement), dict(values))
    return None


class Fixtures:
    """Builds, once each, the rows a factory depends on.

    One instance per :func:`insert_row` call. Everything it creates belongs to
    ``user_id``, including for the forbidden-write attempt, so a trigger that
    checks ownership (``strategy_versions``) fails for the right reason or not
    at all.
    """

    def __init__(self, conn: Connection, user_id: UUID) -> None:
        self.conn = conn
        self.user_id = user_id
        self.n = next(_COUNTER)
        self._made: dict[str, Any] = {}

    # -- small helpers ----------------------------------------------------

    @property
    def tag(self) -> str:
        return f"t{self.n:06d}"

    def digest(self) -> bytes:
        return self.n.to_bytes(32, "big")

    def _once(self, key: str, build: Callable[[], Any]) -> Any:
        if key not in self._made:
            with as_role(self.conn, SEED_ROLE):
                self._made[key] = build()
        return self._made[key]

    # -- prerequisites ----------------------------------------------------

    def instrument(self) -> UUID:
        return self._once(
            "instrument",
            lambda: _insert(
                self.conn,
                "instruments",
                {
                    "env": "testnet",
                    "symbol": f"MOCK-{self.tag}",
                    "product_id": 900_000 + self.n,
                    "display_name": "Mock instrument",
                    "contract_value": "1",
                    "quoting_asset": "USD",
                    "settling_asset": "USD",
                    "tick_size": "0.1",
                    "max_leverage_venue": "20",
                    "market_hours_profile": "always",
                    "listed": True,
                    # 0019 made these mandatory for a *listed* instrument:
                    # `listed` is what the risk engine checks before an entry,
                    # and a liquidation price cannot be computed without them
                    # (rule 11, fail closed). 2% initial / 1% maintenance is a
                    # plausible linear-perp pair and nothing here depends on
                    # the exact figures.
                    "initial_margin_fraction": "0.02",
                    "maintenance_margin_fraction": "0.01",
                },
            ),
        )

    def fx_rate(self) -> datetime:
        """A USDINR rate, returning its timestamp.

        The timestamp is the handle. `fx_rates` has no id, and reference data is
        shared, so a caller that wants to read back what it seeded has to say
        which row it means. It used to be safe to take the newest row instead -
        everything in the table was epoch-era test data - and that stopped being
        true the moment a real rate was written by the ingest. Asking for "the
        latest USDINR rate" in a test now answers with whatever the application
        last wrote, which is a different question and a passing test that proves
        nothing. RECONCILE item 1d, arriving for real.
        """
        ts = EPOCH + timedelta(minutes=self.n)

        def build() -> datetime:
            _insert(
                self.conn,
                "fx_rates",
                {
                    "pair": "USDINR",
                    "ts": ts,
                    "rate": "88.25",
                    "source": "reference_daily",
                },
            )
            return ts

        made: datetime = self._once("fx_rate", build)
        return made

    def orderbook_snapshot(self) -> None:
        """One 2-level book. `bid_levels` must match the array (0019)."""
        instrument_id = self.instrument()
        self._once(
            "orderbook_snapshot",
            lambda: _insert(
                self.conn,
                "orderbook_snapshots",
                {
                    "instrument_id": instrument_id,
                    "ts": EPOCH + timedelta(seconds=30 * self.n),
                    # Strings, not JSON numbers: these are Decimal (the money
                    # rule), and a JSON number is a float.
                    "bids": '[["100.4", "12"], ["100.3", "40"]]',
                    "asks": '[["100.6", "9"], ["100.7", "31"]]',
                    "bid_levels": 2,
                    "ask_levels": 2,
                    "venue_sequence": 1_000 + self.n,
                },
            ),
        )

    def series(self) -> UUID:
        return self._once(
            "series",
            lambda: _insert(
                self.conn,
                "series",
                {
                    "source": "delta",
                    "symbol": f"MOCK-{self.tag}",
                    "instrument_id": self.instrument(),
                    "licence_tag": "displayable",
                },
            ),
        )

    def consent(self) -> UUID:
        """Terms acceptance. 0015 dropped the trigger that used to enforce it.

        The trigger fired on an insert into ``venue_connections``, which is
        archived: there is no key to refuse. The consent row itself still
        matters, so the builder stays.
        """
        return self._once(
            "consent",
            lambda: _insert(
                self.conn,
                "consents",
                {"user_id": self.user_id, "kind": "terms", "version": f"v{self.n}"},
            ),
        )

    def catalogue(self) -> UUID:
        return self._once(
            "catalogue",
            lambda: _insert(
                self.conn,
                "strategy_catalogue",
                {
                    "slug": f"mock-{self.tag}",
                    "version": 1,
                    "name": "Mock strategy",
                    "one_liner": "A strategy that exists so a row can point at it.",
                    "spec": "{}",
                },
            ),
        )

    def strategy(self) -> UUID:
        return self._once(
            "strategy",
            lambda: _insert(
                self.conn,
                "strategies",
                {"user_id": self.user_id, "name": f"Mock {self.tag}", "origin": "plain_words"},
            ),
        )

    def strategy_version(self) -> UUID:
        strategy_id = self.strategy()
        return self._once(
            "strategy_version",
            lambda: _insert(
                self.conn,
                "strategy_versions",
                {
                    "strategy_id": strategy_id,
                    "user_id": self.user_id,
                    "version": 1,
                    "spec": "{}",
                    "spec_hash": self.digest(),
                    "created_by": "user",
                },
            ),
        )

    def risk_limits(self) -> UUID:
        return self._once(
            "risk_limits",
            lambda: _insert(
                self.conn,
                "risk_limits",
                {"user_id": self.user_id, "scope": "account", "budget_paise": 5_000_000},
            ),
        )

    def strategy_run(self) -> UUID:
        version_id = self.strategy_version()
        limits_id = self.risk_limits()
        instrument_id = self.instrument()
        return self._once(
            "strategy_run",
            lambda: _insert(
                self.conn,
                "strategy_runs",
                {
                    "user_id": self.user_id,
                    "strategy_version_id": version_id,
                    "instrument_id": instrument_id,
                    "mode": "paper",
                    "risk_limits_id": limits_id,
                },
            ),
        )

    def backtest(self) -> UUID:
        version_id = self.strategy_version()
        return self._once(
            "backtest",
            lambda: _insert(
                self.conn,
                "backtests",
                {
                    "user_id": self.user_id,
                    "strategy_version_id": version_id,
                    "data_from": EPOCH,
                    "data_to": EPOCH + timedelta(days=30),
                    "engine_version": "test",
                },
            ),
        )

    def trade_card(self) -> UUID:
        instrument_id = self.instrument()
        return self._once(
            "trade_card",
            lambda: _insert(
                self.conn,
                "trade_cards",
                {
                    "user_id": self.user_id,
                    "source_kind": "manual",
                    "owner_kind": "manual",
                    "env": "paper",
                    "instrument_id": instrument_id,
                    "side": "long",
                    "body": "{}",
                    "max_loss_paise": 100_000,
                    "expires_at": EPOCH + timedelta(minutes=10),
                },
            ),
        )

    def _order_values(self, *, env: str = "paper") -> dict[str, Any]:
        return {
            "user_id": self.user_id,
            "role": "entry",
            "client_order_id": f"F-{env}-{self.tag}",
            "instrument_id": self.instrument(),
            "side": "long",
            "order_type": "limit",
            "size_contracts": 1,
            "limit_price": "100.5",
            "leverage": "2",
            "env": env,
        }

    def order(self) -> UUID:
        """A manual order: ``run_id`` null.

        The `_orders` factory below fills `run_id` in instead, so one suite
        covers both sides of the column 0016 added when it collapsed
        `paper_orders` into this table.
        """
        return self._once(
            "order",
            lambda: _insert(self.conn, "orders", self._order_values()),
        )

    def bracket(self) -> UUID:
        order_id = self.order()
        return self._once(
            "bracket",
            lambda: _insert(
                self.conn,
                "brackets",
                {"user_id": self.user_id, "entry_order_id": order_id},
            ),
        )

    def agent(self) -> UUID:
        return self._once(
            "agent",
            lambda: _insert(
                self.conn,
                "agents",
                {"user_id": self.user_id, "brief": "Trade gold when it is calm."},
            ),
        )

    def agent_run(self) -> UUID:
        agent_id = self.agent()
        return self._once(
            "agent_run",
            lambda: _insert(
                self.conn,
                "agent_runs",
                {"agent_id": agent_id, "user_id": self.user_id, "trigger_kind": "schedule"},
            ),
        )

    def position(self) -> UUID:
        """An open paper position, for the tables that hang off a trade.

        ``trade_pattern_tags`` references it (0024). Built here rather than
        reusing the ``_positions`` builder below, because a builder returns a
        mapping for the row under test and a prerequisite has to be inserted.
        """
        instrument_id = self.instrument()
        return self._once(
            "position",
            lambda: _insert(
                self.conn,
                "positions",
                {
                    "user_id": self.user_id,
                    "instrument_id": instrument_id,
                    "env": "paper",
                    "owner_kind": "manual",
                    "size_contracts": 1,
                    "avg_entry": "100.5",
                },
            ),
        )

    def calendar_event(self) -> UUID:
        """One scheduled event. Reference data, so it has an id to point at.

        ``event_cards`` references it (0028). `kind` is one of the seven 0024
        allows; `importance` and `updated_at` take their defaults.
        """
        return self._once(
            "calendar_event",
            lambda: _insert(
                self.conn,
                "calendar_events",
                {
                    "ts": EPOCH + timedelta(days=self.n),
                    "kind": "FOMC",
                    "title": f"Mock event {self.tag}",
                    "instruments": ["XAUTUSD"],
                },
            ),
        )

    def ai_call(self) -> UUID:
        return self._once(
            "ai_call",
            lambda: _insert(
                self.conn,
                "ai_calls",
                {
                    "user_id": self.user_id,
                    "task": "readback",
                    "prompt_version": "v1",
                    "model": "test-model",
                    "tier": "small",
                    "outcome": "ok",
                },
            ),
        )


# ---------------------------------------------------------------------------
# One row-builder per user table
# ---------------------------------------------------------------------------

Builder = Callable[[Fixtures], Mapping[str, Any]]


def _access_requests(fx: Fixtures) -> Mapping[str, Any]:
    return {
        "user_id": fx.user_id,
        "display_name": "Mock Applicant",
        "email": f"applicant-{fx.tag}@fortitude.test",
        "note": "Let me in.",
    }


def _invites(fx: Fixtures) -> Mapping[str, Any]:
    return {"user_id": fx.user_id, "code_hash": fx.digest()}


def _sign_in_codes(fx: Fixtures) -> Mapping[str, Any]:
    return {
        "user_id": fx.user_id,
        "code_hash": fx.digest(),
        "expires_at": EPOCH + timedelta(minutes=10),
        "created_at": EPOCH,
        "channel": "email",
        "delivered_to": f"code-{fx.tag}@fortitude.test",
    }


def _sessions(fx: Fixtures) -> Mapping[str, Any]:
    return {
        "user_id": fx.user_id,
        "token_hash": fx.digest(),
        "expires_at": EPOCH + timedelta(days=30),
    }


def _consents(fx: Fixtures) -> Mapping[str, Any]:
    return {"user_id": fx.user_id, "kind": "agent_risk", "version": f"v{fx.n}"}


def _user_preferences(fx: Fixtures) -> Mapping[str, Any]:
    return {"user_id": fx.user_id, "decide_modes": ["charts", "news"]}


def _order_send_ledger(fx: Fixtures) -> Mapping[str, Any]:
    return {
        "user_id": fx.user_id,
        "client_order_id": f"F-ledger-{fx.tag}",
        "intent_digest": fx.digest(),
        "operation": "place_bracket",
    }


def _strategies(fx: Fixtures) -> Mapping[str, Any]:
    return {"user_id": fx.user_id, "name": f"Strategy {fx.tag}", "origin": "chart_line"}


def _strategy_versions(fx: Fixtures) -> Mapping[str, Any]:
    return {
        "strategy_id": fx.strategy(),
        "user_id": fx.user_id,
        "version": 2,
        "spec": "{}",
        "spec_hash": fx.digest(),
        "created_by": "ai_readback",
    }


def _backtests(fx: Fixtures) -> Mapping[str, Any]:
    return {
        "user_id": fx.user_id,
        "strategy_version_id": fx.strategy_version(),
        "data_from": EPOCH,
        "data_to": EPOCH + timedelta(days=90),
        "engine_version": "test",
    }


def _backtest_trades(fx: Fixtures) -> Mapping[str, Any]:
    return {
        "backtest_id": fx.backtest(),
        "user_id": fx.user_id,
        "entry_ts": EPOCH,
        "exit_ts": EPOCH + timedelta(hours=4),
        "side": "long",
        "entry_px": "100",
        "exit_px": "101",
        "size": "1",
        "pnl_paise": 12_345,
    }


def _strategy_runs(fx: Fixtures) -> Mapping[str, Any]:
    return {
        "user_id": fx.user_id,
        "catalogue_id": fx.catalogue(),
        "instrument_id": fx.instrument(),
        "mode": "live",
        "risk_limits_id": fx.risk_limits(),
    }


def _agents(fx: Fixtures) -> Mapping[str, Any]:
    return {"user_id": fx.user_id, "brief": "Stay flat unless silver is trending."}


def _mandates(fx: Fixtures) -> Mapping[str, Any]:
    return {"user_id": fx.user_id, "agent_id": fx.agent(), "body": "{}"}


def _agent_runs(fx: Fixtures) -> Mapping[str, Any]:
    return {
        "agent_id": fx.agent(),
        "user_id": fx.user_id,
        "trigger_kind": "move",
        "facts_digest": fx.digest(),
        "outcome": "noop",
    }


def _agent_actions(fx: Fixtures) -> Mapping[str, Any]:
    return {
        "agent_run_id": fx.agent_run(),
        "user_id": fx.user_id,
        "kind": "noop",
        "reason_code": "nothing_to_do",
    }


def _trade_cards(fx: Fixtures) -> Mapping[str, Any]:
    return {
        "user_id": fx.user_id,
        "source_kind": "chart",
        "owner_kind": "manual",
        "env": "paper",
        "instrument_id": fx.instrument(),
        "side": "short",
        "body": "{}",
        "max_loss_paise": 250_000,
        "target_gain_paise": 500_000,
        "expires_at": EPOCH + timedelta(minutes=10),
    }


def _intent_receipts(fx: Fixtures) -> Mapping[str, Any]:
    return {
        "user_id": fx.user_id,
        "trade_card_id": fx.trade_card(),
        "user_words": "buy some gold",
        "card_snapshot": "{}",
        "card_hash": fx.digest(),
        "approval_kind": "tap",
    }


def _orders(fx: Fixtures) -> Mapping[str, Any]:
    """A strategy-run order, so `run_id` is exercised (0016).

    ``Fixtures.order()`` builds the manual case with ``run_id`` null.
    """
    return {
        **fx._order_values(),
        "client_order_id": f"F-order2-{fx.tag}",
        "trade_card_id": fx.trade_card(),
        "run_id": fx.strategy_run(),
    }


def _brackets(fx: Fixtures) -> Mapping[str, Any]:
    return {"user_id": fx.user_id, "entry_order_id": fx.order(), "stop_qty": 1}


def _order_transitions(fx: Fixtures) -> Mapping[str, Any]:
    return {
        "order_id": fx.order(),
        "user_id": fx.user_id,
        "from_state": "proposed",
        "to_state": "checked",
        "cause": "card_build risk check passed",
    }


def _fills(fx: Fixtures) -> Mapping[str, Any]:
    return {
        "user_id": fx.user_id,
        "order_id": fx.order(),
        "venue_fill_id": f"fill-{fx.tag}",
        "price": "100.5",
        "size_contracts": 1,
        "fee_paise": 120,
        "liquidity": "maker",
        "ts": EPOCH,
        "env": "paper",
        "run_id": fx.strategy_run(),
        # 0022 made these two part of the row: a rupee figure has to be
        # recomputable from the fill, which needs the rate it was frozen at.
        "fx_rate": "88.25",
        "gst_paise": 22,
    }


def _positions(fx: Fixtures) -> Mapping[str, Any]:
    return {
        "user_id": fx.user_id,
        "instrument_id": fx.instrument(),
        "env": "paper",
        "owner_kind": "strategy_run",
        "owner_id": fx.strategy_run(),
        "run_id": fx.strategy_run(),
        "size_contracts": -1,
        "avg_entry": "100.5",
    }


def _instrument_owners(fx: Fixtures) -> Mapping[str, Any]:
    return {
        "user_id": fx.user_id,
        "env": "paper",
        "instrument_id": fx.instrument(),
        "owner_kind": "manual",
    }


def _risk_limits(fx: Fixtures) -> Mapping[str, Any]:
    return {
        "user_id": fx.user_id,
        "scope": "manual",
        "scope_id": uuid4(),
        "budget_paise": 2_500_000,
    }


def _risk_checks(fx: Fixtures) -> Mapping[str, Any]:
    # `card_build`, not `pre_send`: a restrictive policy lets only
    # fortitude_system write a pre_send row, and that rule has its own test.
    return {
        "user_id": fx.user_id,
        "trade_card_id": fx.trade_card(),
        "phase": "card_build",
        "passed": True,
        "results": "{}",
        "engine_version": "test",
    }


def _guard_state(fx: Fixtures) -> Mapping[str, Any]:
    return {
        "user_id": fx.user_id,
        "instrument_id": fx.instrument(),
        "trading_day": date(2026, 11, 1),
        "stopouts_today": 1,
    }


def _kill_switches(fx: Fixtures) -> Mapping[str, Any]:
    return {"scope": "user", "user_id": fx.user_id, "engaged": False, "reason": "test"}


def _stop_receipts(fx: Fixtures) -> Mapping[str, Any]:
    """K5. One live receipt per trader, which is why `engaged_at` varies."""
    return {
        "user_id": fx.user_id,
        "engaged_at": EPOCH + timedelta(minutes=next(_COUNTER)),
        "reason": "user_pressed_stop",
        "elapsed_ms": 180,
    }


def _close_all_tokens(fx: Fixtures) -> Mapping[str, Any]:
    return {
        "user_id": fx.user_id,
        "issued_at": EPOCH + timedelta(minutes=next(_COUNTER)),
        "result_paise": -250_000,
    }


def _alerts(fx: Fixtures) -> Mapping[str, Any]:
    return {"user_id": fx.user_id, "kind": "stop_missing", "title": "Your stop is not resting"}


def _push_subscriptions(fx: Fixtures) -> Mapping[str, Any]:
    return {
        "user_id": fx.user_id,
        "endpoint": f"https://push.example.test/{fx.tag}",
        "p256dh": "not-a-real-key",
        "auth": "not-a-real-auth",
    }


def _feedback(fx: Fixtures) -> Mapping[str, Any]:
    return {"user_id": fx.user_id, "screen_id": "S14", "text": "The card was clear."}


def _ai_calls(fx: Fixtures) -> Mapping[str, Any]:
    return {
        "user_id": fx.user_id,
        "task": "explain",
        "prompt_version": "v1",
        "model": "test-model",
        "tier": "small",
        "outcome": "ok",
        "cost_paise": 12,
    }


def _ai_costs(fx: Fixtures) -> Mapping[str, Any]:
    # Keyed on (user_id, day), so the day comes from the counter.
    return {
        "user_id": fx.user_id,
        "day": date(2026, 1, 1) + timedelta(days=fx.n),
        "cost_paise": 400,
        "calls": 3,
    }


def _events(fx: Fixtures) -> Mapping[str, Any]:
    return {
        "user_id": fx.user_id,
        "name": "card_viewed",
        "mode": "chart",
        "starting_point": "charts",
        "stated_preference": ["charts"],
        "screen_id": "S14",
    }


def _audit_events(fx: Fixtures) -> Mapping[str, Any]:
    return {
        "user_id": fx.user_id,
        "actor_kind": "user",
        "actor_id": str(fx.user_id),
        "action": "card.created",
        "subject_kind": "trade_card",
        "subject_id": str(uuid4()),
        "inputs": "{}",
        "payload_hash": fx.digest(),
    }


def _access_log(fx: Fixtures) -> Mapping[str, Any]:
    return {
        "user_id": fx.user_id,
        "accessor_kind": "user",
        "accessor_id": str(fx.user_id),
        "resource_kind": "position",
        "resource_id": str(uuid4()),
        "purpose": "he opened the positions screen",
    }


def _jobs(fx: Fixtures) -> Mapping[str, Any]:
    return {"user_id": fx.user_id, "queue": "default", "kind": "sync_instruments"}


# ---------------------------------------------------------------------------
# 0021-0028: the tables the eight schema requests added
# ---------------------------------------------------------------------------


def _paper_accounts(fx: Fixtures) -> Mapping[str, Any]:
    # Keyed on user_id alone, like user_preferences: one row per trader, so the
    # isolation test's forbidden write is for a third user and not a second row.
    return {"user_id": fx.user_id, "starting_paise": 2_500_000}


def _paper_account_resets(fx: Fixtures) -> Mapping[str, Any]:
    return {
        "user_id": fx.user_id,
        "at": EPOCH + timedelta(days=fx.n),
        "old_paise": 2_500_000,
        "new_paise": 4_000_000,
        "positions_closed": 1,
    }


def _paper_ledger(fx: Fixtures) -> Mapping[str, Any]:
    return {
        "user_id": fx.user_id,
        "kind": "deposit",
        "amount_paise": 2_500_000,
        "at": EPOCH + timedelta(minutes=fx.n),
    }


def _funding_charges(fx: Fixtures) -> Mapping[str, Any]:
    # Keyed on (user_id, instrument_id, interval_end), so the counter has to
    # reach the interval: that key is what stops a replay charging him twice.
    return {
        "user_id": fx.user_id,
        "instrument_id": fx.instrument(),
        "interval_end": EPOCH + timedelta(hours=8 * fx.n),
        "rate": "0.0001",
        "notional_usd": "1000",
        "amount_paise": -120,
    }


def _recon_runs(fx: Fixtures) -> Mapping[str, Any]:
    return {
        "user_id": fx.user_id,
        "started_at": EPOCH + timedelta(seconds=10 * fx.n),
        "finished_at": EPOCH + timedelta(seconds=10 * fx.n + 1),
        "drifts": "[]",
        "fixed": False,
    }


def _missed_cards(fx: Fixtures) -> Mapping[str, Any]:
    # Unique on trade_card_id: a card expires once.
    return {
        "user_id": fx.user_id,
        "trade_card_id": fx.trade_card(),
        "expired_at": EPOCH + timedelta(minutes=10),
        "quiet_hours": True,
    }


def _daily_summaries(fx: Fixtures) -> Mapping[str, Any]:
    # Keyed on (user_id, trading_day), so the day comes from the counter.
    return {
        "user_id": fx.user_id,
        "trading_day": date(2026, 1, 1) + timedelta(days=fx.n),
        "body": "{}",
    }


def _chart_drawings(fx: Fixtures) -> Mapping[str, Any]:
    return {
        "user_id": fx.user_id,
        "instrument_id": fx.instrument(),
        "kind": "horizontal",
        # Prices as strings: they are Decimal, and a JSON number is a float.
        "points": '[{"time": 1767225600, "price": "100.5"}]',
    }


def _trade_pattern_tags(fx: Fixtures) -> Mapping[str, Any]:
    return {
        "user_id": fx.user_id,
        "position_id": fx.position(),
        "pattern": "late_night",
    }


def _nudge_events(fx: Fixtures) -> Mapping[str, Any]:
    return {
        "user_id": fx.user_id,
        "card_id": fx.trade_card(),
        "pattern": "revenge_trade",
        "wording_source": "fixed",
        "action": "cancel",
        "cost_json": '[{"text": "You stopped out an hour ago."}]',
    }


def _nudge_preferences(fx: Fixtures) -> Mapping[str, Any]:
    # Keyed on (user_id, pattern): one row per user is all a factory needs.
    return {"user_id": fx.user_id, "pattern": "late_night", "fewer": True}


def _strategy_run_state(fx: Fixtures) -> Mapping[str, Any]:
    return {"user_id": fx.user_id, "run_id": fx.strategy_run()}


def _strategy_signals(fx: Fixtures) -> Mapping[str, Any]:
    return {
        "user_id": fx.user_id,
        "run_id": fx.strategy_run(),
        "instrument_id": fx.instrument(),
        "case_id": f"case-{fx.tag}",
        "case_label": "Trend up",
        "kind": "entry",
        "side": "long",
        "stop_pct": "3",
        "bar_ts": EPOCH,
        "decided_at": EPOCH,
    }


def _explainer_seen(fx: Fixtures) -> Mapping[str, Any]:
    # Keyed on (user_id, term), so the term comes from the counter.
    return {"user_id": fx.user_id, "term": f"funding-{fx.tag}"}


def _research_answers(fx: Fixtures) -> Mapping[str, Any]:
    return {
        "user_id": fx.user_id,
        "instrument": "XAUTUSD",
        "question": "What happened around that move?",
        "fact_ids": ["fact_1", "fact_2"],
        "answer": "{}",
        "ai_call_id": fx.ai_call(),
    }


def _strategy_run_updates(fx: Fixtures) -> Mapping[str, Any]:
    return {
        "run_id": fx.strategy_run(),
        "user_id": fx.user_id,
        "from_version": 1,
        "to_version": 2,
        "limits": "{}",
        "confirmed_at": EPOCH,
    }


def _rule_drafts(fx: Fixtures) -> Mapping[str, Any]:
    return {
        "user_id": fx.user_id,
        "session_id": f"session-{fx.tag}",
        # His typed messages only. Never a model reply (rule 3).
        "user_words": ["buy gold when it is calm"],
        "turns": 1,
    }


def _event_cards(fx: Fixtures) -> Mapping[str, Any]:
    return {
        "user_id": fx.user_id,
        "agent_run_id": fx.agent_run(),
        "event_id": fx.calendar_event(),
    }


FACTORIES: dict[str, Builder] = {
    "access_log": _access_log,
    "access_requests": _access_requests,
    "agent_actions": _agent_actions,
    "agent_runs": _agent_runs,
    "agents": _agents,
    "ai_calls": _ai_calls,
    "ai_costs": _ai_costs,
    "alerts": _alerts,
    "audit_events": _audit_events,
    "backtest_trades": _backtest_trades,
    "backtests": _backtests,
    "brackets": _brackets,
    "chart_drawings": _chart_drawings,
    "consents": _consents,
    "daily_summaries": _daily_summaries,
    "event_cards": _event_cards,
    "events": _events,
    "explainer_seen": _explainer_seen,
    "feedback": _feedback,
    "fills": _fills,
    "funding_charges": _funding_charges,
    "guard_state": _guard_state,
    "instrument_owners": _instrument_owners,
    "intent_receipts": _intent_receipts,
    "invites": _invites,
    "jobs": _jobs,
    "kill_switches": _kill_switches,
    "close_all_tokens": _close_all_tokens,
    "stop_receipts": _stop_receipts,
    "mandates": _mandates,
    "missed_cards": _missed_cards,
    "nudge_events": _nudge_events,
    "nudge_preferences": _nudge_preferences,
    "strategy_run_state": _strategy_run_state,
    "strategy_signals": _strategy_signals,
    "order_send_ledger": _order_send_ledger,
    "order_transitions": _order_transitions,
    "orders": _orders,
    "paper_account_resets": _paper_account_resets,
    "paper_accounts": _paper_accounts,
    "paper_ledger": _paper_ledger,
    "positions": _positions,
    "push_subscriptions": _push_subscriptions,
    "recon_runs": _recon_runs,
    "research_answers": _research_answers,
    "risk_checks": _risk_checks,
    "risk_limits": _risk_limits,
    "rule_drafts": _rule_drafts,
    "sessions": _sessions,
    "sign_in_codes": _sign_in_codes,
    "strategies": _strategies,
    "strategy_run_updates": _strategy_run_updates,
    "strategy_runs": _strategy_runs,
    "strategy_versions": _strategy_versions,
    "trade_cards": _trade_cards,
    "trade_pattern_tags": _trade_pattern_tags,
    "user_preferences": _user_preferences,
}


def insert_row(conn: Connection, table: str, *, user_id: UUID) -> None:
    """Insert one valid row into ``table``, owned by ``user_id``.

    The prerequisites are seeded as ``fortitude_system``; this insert runs as
    whatever role the caller is acting as, because that is what the isolation
    test is measuring.
    """
    fixtures = Fixtures(conn, user_id)
    _insert(conn, table, FACTORIES[table](fixtures))
