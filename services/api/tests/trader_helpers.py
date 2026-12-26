"""Seeds for the trader-screen tests: a signed-in trader and the rows a screen reads."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import httpx
from api_helpers import World, finish_onboarding, invite_and_sign_in, sign_in

from fortitude_api.store_trader import CatalogueRow, InstrumentRef

NOW = datetime(2026, 11, 9, 4, 0, tzinfo=UTC)


async def trader(w: World) -> tuple[httpx.AsyncClient, dict[str, str], UUID]:
    w.store.add_user(email="founder@example.com", role="admin")
    ah = await sign_in(w, w.client, "founder@example.com")
    client, th = await invite_and_sign_in(w, ah, w.client)
    await finish_onboarding(client, th)
    uid = next(u.id for u in w.store.state.users.values() if u.email == "ravi@example.com")
    return client, th, uid


def summary(
    *,
    trades: int = 40,
    deepest: int = 340_000,
    net: int = 1_250_000,
    warnings: list[str] | None = None,
) -> dict[str, Any]:
    start = datetime(2023, 11, 4, tzinfo=UTC)
    equity = [
        [(start + timedelta(days=30 * i)).isoformat(), v]
        for i, v in enumerate([0, 200_000, 500_000, 160_000, 300_000, 900_000, net])
    ]
    return {
        "trades": trades,
        "worst_month_paise": -150_000,
        "deepest_fall_paise": deepest,
        "net_pnl_paise": net,
        "fees_paise": 80_000,
        "funding_paise": 20_000,
        "slippage_paise": 10_000,
        "budget_paise": 2_500_000,
        "risk_per_trade_paise": 50_000,
        "data_from": "2023-11-04T00:00:00+00:00",
        "data_to": "2026-11-04T00:00:00+00:00",
        "engine_version": "lab-1.0.0",
        "warnings": warnings or [],
        "equity": equity,
    }


def gate(*, losses: int, passed: bool = True) -> dict[str, Any]:
    return {
        "outcome": "passed" if passed else "did_not_pass",
        "tests": [
            {
                "name": "bootstrap",
                "passed": passed,
                "detail": "x",
                "counts": [["runs", 1000], ["ended_in_loss", losses]],
            }
        ],
        "reasons": []
        if passed
        else ["Did not pass: Not positive after fees, funding and slippage"],
        "robustness_lines": [
            "0 of 1,000 reshuffles of the trade order ran into the 15% loss limit",
            f"{losses} of 1,000 resamples of the trades ended in a loss",
        ],
        "computed_at": NOW.isoformat(),
        "thresholds": {"stale_after_days": 35},
    }


def spec(instrument: str = "GOLD", name: str = "Gold trend-follower") -> dict[str, Any]:
    return {
        "name": name,
        "version": 1,
        "instrument": instrument,
        "timeframe": "1d",
        "source": {
            "idea": "Trend following.",
            "url": "https://en.wikipedia.org/wiki/Trend_following",
        },
        "cases": [
            {
                "id": "trend",
                "label": "Long in an uptrend",
                "direction": "long",
                "entry": {"all_of": [{"type": "ma", "kind": "sma", "period": 100, "op": "above"}]},
                "stop": {"pct_from_entry": "3"},
            }
        ],
    }


def row(
    slug: str,
    name: str,
    *,
    losses: int = 100,
    deepest: int = 340_000,
    status: str = "listed",
    gate_status: str = "passed",
    net: int = 1_250_000,
    version: int = 1,
    instrument: str = "GOLD",
    trades: int = 40,
    with_summary: bool = True,
) -> CatalogueRow:
    return CatalogueRow(
        id=uuid4(),
        slug=slug,
        version=version,
        name=name,
        one_liner="x",
        spec=spec(instrument, name),
        status=status,
        gate_status=gate_status,
        gate_checked_at=NOW,
        gate_result=gate(losses=losses, passed=gate_status == "passed"),
        backtest_summary=summary(trades=trades, deepest=deepest, net=net) if with_summary else {},
        paper_started_at=NOW - timedelta(days=5) if status == "paper" else None,
        source_url=None,
        source_idea=None,
    )


def seed_gold(w: World) -> InstrumentRef:
    inst = InstrumentRef(uuid4(), "XAUTUSD", "Gold")
    w.store.state.t.instruments["XAUTUSD"] = inst
    return inst
