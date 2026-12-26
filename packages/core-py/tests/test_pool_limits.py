"""The connection budget (R4): pool size and overflow come from config, checked."""

from __future__ import annotations

from pathlib import Path

import pytest

from fortitude_core.db import pool_limits

ROOT = Path(__file__).resolve().parents[3]


def test_defaults_keep_the_old_five_and_five() -> None:
    assert pool_limits({}) == (5, 5)


def test_both_numbers_come_from_the_environment() -> None:
    assert pool_limits({"DB_POOL_SIZE": "2", "DB_MAX_OVERFLOW": "3"}) == (2, 3)
    assert pool_limits({"DB_POOL_SIZE": " ", "DB_MAX_OVERFLOW": "0"}) == (5, 0)


@pytest.mark.parametrize(
    "env",
    [{"DB_POOL_SIZE": "0"}, {"DB_POOL_SIZE": "two"}, {"DB_MAX_OVERFLOW": "-1"}],
)
def test_a_bad_value_is_refused_not_defaulted(env: dict[str, str]) -> None:
    with pytest.raises(ValueError):
        pool_limits(env)


def test_prod_budget_fits_under_max_connections() -> None:
    """Seven pools on the box at the prod defaults, plus the agent's two, under 50."""
    values = {"DB_POOL_SIZE": "2", "DB_MAX_OVERFLOW": "3"}
    size, overflow = pool_limits(values)
    pools, agent_connections, max_connections = 7, 2, 50
    peak = pools * (size + overflow) + agent_connections
    # Leave at least ten for psql, the nightly pg_dump and a migration.
    assert peak <= max_connections - 10, peak


def test_one_service_can_be_given_a_bigger_pool() -> None:
    from fortitude_core.db import pool_limits

    env = {
        "DB_POOL_SIZE": "2",
        "DB_MAX_OVERFLOW": "3",
        "DB_POOL_SIZE_ENGINE": "4",
        "DB_MAX_OVERFLOW_ENGINE": "4",
    }
    assert pool_limits({**env, "SERVICE_NAME": "engine"}) == (4, 4)
    assert pool_limits({**env, "SERVICE_NAME": "api"}) == (2, 3)
    assert pool_limits({**env}) == (2, 3)
