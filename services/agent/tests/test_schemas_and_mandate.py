"""mandate.v1 and agent_proposal.v1; signing; widening; expiry."""

from __future__ import annotations

import re
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal
from typing import Any

import pytest
from pydantic import ValidationError

from fortitude_agent import mandate as mr
from fortitude_agent.config import AgentConfig
from fortitude_agent.scenario import NOW, default_body, make, signed_mandate
from fortitude_agent.schemas import AgentProposal, TriggerDecision, json_schema

MONEY = re.compile(
    r"size|leverage|qty|quantity|notional|margin|paise|rupee|inr|usd|amount|lots?|contracts?|funding|"
    r"cost|price_in|budget|fee",
    re.IGNORECASE,
)


def _property_names(node: Any) -> list[str]:
    names: list[str] = []
    if isinstance(node, dict):
        for key, value in node.items():
            if key == "properties" and isinstance(value, dict):
                names.extend(value)
            names.extend(_property_names(value))
    elif isinstance(node, list):
        for item in node:
            names.extend(_property_names(item))
    return names


def test_agent_proposal_has_no_money() -> None:
    for model in (AgentProposal, TriggerDecision):
        names = _property_names(json_schema(model))
        assert names, "schema should have properties"
        assert not [n for n in names if MONEY.search(n)], names


def test_proposal_without_a_stop_or_invalidation_is_rejected() -> None:
    base = {
        "kind": "trade",
        "instrument": "XAUTUSD",
        "side": "long",
        "stop_distance": "40",
        "thesis": "t",
        "case_for": "a",
        "case_against": "b",
        "invalidation": {"kind": "time", "minutes_after_event": 60},
    }
    AgentProposal.model_validate(base)
    for missing in ("stop_distance", "invalidation"):
        with pytest.raises(ValidationError):
            AgentProposal.model_validate({k: v for k, v in base.items() if k != missing})
    with pytest.raises(ValidationError):
        AgentProposal.model_validate({**base, "leverage": 3})
    with pytest.raises(ValidationError):
        AgentProposal.model_validate({**base, "size": 10})


def test_nothing_carries_no_trade_fields() -> None:
    AgentProposal.model_validate({"kind": "nothing"})
    with pytest.raises(ValidationError):
        AgentProposal.model_validate({"kind": "nothing", "instrument": "XAUTUSD"})


def test_mandate_with_leverage_6x_is_refused_by_the_schema() -> None:
    with pytest.raises(ValidationError):
        default_body(max_leverage=Decimal("6"))
    default_body(max_leverage=Decimal("5"))


def test_mandate_refuses_unknown_instrument_and_disordered_limits() -> None:
    with pytest.raises(ValidationError):
        default_body(instruments=("BTCUSD",))
    with pytest.raises(ValidationError):
        default_body(loss_per_trade_bps=900, daily_loss_bps=500)


def test_signing_needs_an_app_session_and_a_slide() -> None:
    cfg = AgentConfig()
    draft = replace(
        signed_mandate(), status="draft", signed_at=None, signed_via=None, expires_at=None
    )
    for channel in ("push", "chat", "whatsapp", "api"):
        with pytest.raises(mr.SigningRefused, match="Open the app to sign"):
            mr.sign(draft, mr.SigningContext(channel, True, True), NOW, cfg)
    with pytest.raises(mr.SigningRefused):
        mr.sign(draft, mr.SigningContext("app", False, True), NOW, cfg)
    with pytest.raises(mr.SigningRefused, match="Slide"):
        mr.sign(draft, mr.SigningContext("app", True, False), NOW, cfg)
    signed = mr.sign(draft, mr.SigningContext("app", True, True), NOW, cfg)
    assert signed.status == "signed" and signed.signed_via == "app_tap"
    assert signed.expires_at == NOW + timedelta(days=14)


def test_widening_leaves_the_old_version_in_force_until_signed() -> None:
    current = signed_mandate()
    wider, widened = mr.propose_change(current, default_body(budget_paise=8_000_000), "m-2")
    assert widened == ["budget_paise"] and wider.status == "draft"
    assert mr.is_active(current, NOW) and not mr.is_active(wider, NOW)
    narrower, none = mr.propose_change(current, default_body(budget_paise=2_000_000), "m-3")
    assert none == [] and narrower.status == "signed" and narrower.expires_at == current.expires_at


def test_widening_detects_each_loosening() -> None:
    old = default_body()
    assert mr.widened_fields(old, default_body(instruments=("XAUTUSD", "SLVONUSD", "OILUSD"))) == [
        "instruments"
    ]
    assert "approval" in mr.widened_fields(old, default_body(approval="automatic"))
    assert "max_open_positions" in mr.widened_fields(old, default_body(max_open_positions=4))
    assert mr.widened_fields(old, default_body(instruments=("XAUTUSD",))) == []


def test_after_day_14_the_mandate_is_not_active() -> None:
    m = signed_mandate()
    assert mr.is_active(m, m.signed_at + timedelta(days=13, hours=23))  # type: ignore[operator]
    assert not mr.is_active(m, m.signed_at + timedelta(days=14))  # type: ignore[operator]
    assert mr.needs_renewal_notice(m, m.expires_at - timedelta(days=2), AgentConfig())  # type: ignore[operator]


async def test_no_new_proposals_after_day_14_clock_driven() -> None:
    from fortitude_agent.scenario import good_reply, reply_of
    from fortitude_agent.scheduler import event_slots

    sc = make(replies=[reply_of(good_reply())])
    sc.clock.at = sc.agent.mandate.expires_at + timedelta(hours=1)  # type: ignore[union-attr]
    slot = event_slots("agent-1", sc.event, sc.cfg)[0]
    result = await sc.runner.run_event_slot(sc.agent, slot)
    assert result is not None and result.reason_code == "mandate_expired"
    assert not sc.cards.rows and not sc.transport.seen


def test_agent_cannot_change_mandate() -> None:
    """The loop's modules import only read-side mandate helpers."""
    import ast
    import pathlib

    root = pathlib.Path(__file__).resolve().parents[1] / "fortitude_agent"
    forbidden = {"sign", "propose_change", "supersede", "SigningContext"}
    for name in ("runner.py", "proposals.py", "gateway.py", "triggers.py", "facts.py"):
        tree = ast.parse((root / name).read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module == "fortitude_agent.mandate":
                assert not forbidden & {a.name for a in node.names}, name
            if (
                isinstance(node, ast.Attribute)
                and isinstance(node.value, ast.Name)
                and node.value.id == "mandate_rules"
            ):
                assert node.attr not in forbidden, (name, node.attr)
