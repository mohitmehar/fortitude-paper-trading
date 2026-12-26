"""The engine's HTTP surface."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from fortitude_engine.main import app

#   tests -> engine -> services -> repo root
EXAMPLES = Path(__file__).resolve().parents[3] / "packages" / "schemas" / "examples"


@pytest.fixture
def client() -> TestClient:
    return TestClient(app)


@pytest.fixture
def spec() -> dict[str, Any]:
    with (EXAMPLES / "strategy_spec.v1.valid.json").open(encoding="utf-8") as handle:
        loaded: dict[str, Any] = json.load(handle)
    return loaded


class TestHealth:
    def test_reports_ok(self, client: TestClient) -> None:
        response = client.get("/health")
        assert response.status_code == 200
        assert response.json()["status"] == "ok"

    def test_admits_the_fee_rates_are_unverified(self, client: TestClient) -> None:
        """Until someone checks them against each venue, this must stay false."""
        body = client.get("/health").json()
        assert body["rates_verified"] is False

    def test_lists_every_venue_it_can_price(self, client: TestClient) -> None:
        venues = {v["venue"] for v in client.get("/health").json()["venues"]}
        assert venues == {"OTHER", "DELTA", "MOCHA"}


class TestSpecValidation:
    def test_a_valid_spec_is_reported_valid_but_not_runnable(
        self, client: TestClient, spec: dict[str, Any]
    ) -> None:
        body = client.post("/spec/validate", json={"spec": spec}).json()

        assert body["valid"] is True
        assert body["runnable"] is False
        assert len(body["unconfirmed_assumptions"]) == 2

    def test_confirming_assumptions_makes_it_runnable(
        self, client: TestClient, spec: dict[str, Any]
    ) -> None:
        for assumption in spec["assumptions"]:
            assumption["confirmed"] = True

        body = client.post("/spec/validate", json={"spec": spec}).json()
        assert body["runnable"] is True

    def test_problems_carry_a_path_the_card_can_highlight(
        self, client: TestClient, spec: dict[str, Any]
    ) -> None:
        spec["entry"]["all"][1]["op"] = "nonsense"
        body = client.post("/spec/validate", json={"spec": spec}).json()

        assert body["valid"] is False
        assert any(p["path"].startswith("entry.all[1]") for p in body["problems"])

    def test_warnings_come_back_separately_from_problems(
        self, client: TestClient, spec: dict[str, Any]
    ) -> None:
        """Ignoring funding is allowed; the card shows it in amber, not red."""
        spec["costs"]["funding"] = "ignore"
        spec["exit"]["any"] = [{"stop_loss_pct": 3}]

        body = client.post("/spec/validate", json={"spec": spec}).json()

        assert body["valid"] is True
        assert body["problems"] == []
        assert any("largest cost" in w["message"] for w in body["warnings"])

    def test_rubbish_input_is_rejected_not_crashed(self, client: TestClient) -> None:
        body = client.post("/spec/validate", json={"spec": {"nope": True}}).json()
        assert body["valid"] is False
        assert body["problems"]
