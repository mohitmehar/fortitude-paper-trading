"""Stand in for the worker in the strategy-run browser test (ADR 0015).

    uv run python apps/web/e2e/support/strategy.py list
    uv run python apps/web/e2e/support/strategy.py signal <email> entry|exit

``list`` puts one launch strategy on the marketplace, as the desk would after its
checks. ``signal`` writes the row the worker writes when a candle closes and the
strategy decides something. Everything after that row - the card, the checks, the
order, the alert, the exit - is the real engine's, running beside the api
(``serve_api.py``). What the worker decides, and when, has its own tests.
"""

from __future__ import annotations

import json
import os
import sys
from datetime import UTC, datetime, timedelta

import psycopg

from fortitude_core.config import dotenv_into_environ
from fortitude_worker.lab.launch import load_launch_strategies

SLUG = "gold-trend-quick-exit"


def _summary(now: datetime) -> dict[str, object]:
    start = now - timedelta(days=900)
    return {
        "trades": 40,
        "worst_month_paise": -150_000,
        "deepest_fall_paise": 340_000,
        "net_pnl_paise": 1_250_000,
        "fees_paise": 80_000,
        "funding_paise": 20_000,
        "slippage_paise": 10_000,
        "budget_paise": 2_500_000,
        "risk_per_trade_paise": 50_000,
        "data_from": start.isoformat(),
        "data_to": now.isoformat(),
        "engine_version": "lab-e2e",
        "warnings": [],
        "equity": [[start.isoformat(), 0], [now.isoformat(), 1_250_000]],
    }


def _list(conn: psycopg.Connection, now: datetime) -> None:
    spec = load_launch_strategies()[SLUG]
    gate = {
        "outcome": "passed",
        "tests": [
            {
                "name": "bootstrap",
                "passed": True,
                "detail": "e2e",
                "counts": [["runs", 1000], ["ended_in_loss", 100]],
            }
        ],
        "reasons": [],
        "robustness_lines": ["100 of 1,000 resamples of the trades ended in a loss"],
        "computed_at": now.isoformat(),
        "thresholds": {"stale_after_days": 35},
    }
    conn.execute(
        """insert into strategy_catalogue (slug, version, name, one_liner, spec, status,
             gate_status, gate_checked_at, gate_result, backtest_summary)
           values (%s, 1, 'Gold trend, quick exit', 'Buys gold in an uptrend.', %s, 'listed',
             'passed', %s, %s, %s)
           on conflict (slug, version) do nothing""",
        (SLUG, json.dumps(spec), now, json.dumps(gate), json.dumps(_summary(now))),
    )


def _signal(conn: psycopg.Connection, now: datetime, email: str, kind: str) -> None:
    run = conn.execute(
        """select r.id, r.user_id, r.instrument_id from strategy_runs r
             join users u on u.id = r.user_id
            where u.email = %s and r.status = 'running'""",
        (email,),
    ).fetchone()
    if run is None:
        raise SystemExit(f"{email} has nothing switched on")
    case = load_launch_strategies()[SLUG]["cases"][0]
    conn.execute(
        """insert into strategy_signals (user_id, run_id, instrument_id, case_id, case_label,
             kind, side, stop_pct, exit_reason, bar_ts, decided_at)
           values (%s, %s, %s, %s, %s, %s, 'long', %s, %s, %s, %s)""",
        (
            run[1],
            run[0],
            run[2],
            case["id"],
            case["label"],
            kind,
            case["stop"]["pct_from_entry"] if kind == "entry" else None,
            "signal" if kind == "exit" else None,
            now - timedelta(days=1),
            now,
        ),
    )


def main() -> None:
    dotenv_into_environ(".env")
    url = os.environ["DATABASE_URL_SYSTEM"].replace("+psycopg", "")
    now = datetime.now(UTC)
    with psycopg.connect(url) as conn:
        if sys.argv[1] == "list":
            _list(conn, now)
        else:
            _signal(conn, now, sys.argv[2], sys.argv[3])


if __name__ == "__main__":
    main()
