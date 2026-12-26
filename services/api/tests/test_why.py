"""'Why did this happen' (C1, S28): one query, seven sections, no model."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest
from api_helpers import World, finish_onboarding, invite_and_sign_in, sign_in

from fortitude_api import why
from fortitude_api.why import SECTIONS, TRACE_SQL, build_trace

ORDER = "FT-1124-0047"


def doc(
    *,
    source: str = "manual",
    owner: str = "manual",
    approval: str = "tap",
    words: str | None = None,
    transitions: list[dict[str, Any]] | None = None,
    card: bool = True,
    filled: int = 3,
    position: dict[str, Any] | None = None,
) -> dict[str, Any]:
    entry = {
        "id": str(uuid4()),
        "client_order_id": ORDER,
        "role": "entry",
        "side": "long",
        "order_type": "limit",
        "size_contracts": 3,
        "filled_contracts": filled,
        "instrument": "Gold",
        "created_at": "2026-11-09T04:00:00+00:00",
    }
    stop = {**entry, "client_order_id": ORDER + "-S", "role": "stop", "order_type": "stop_market"}
    target = {**entry, "client_order_id": ORDER + "-T", "role": "target"}
    return {
        "order_id": entry["id"],
        "orders": [entry, stop, target],
        "transitions": transitions
        if transitions is not None
        else [
            {
                "client_order_id": ORDER,
                "from_state": None,
                "to_state": "sent",
                "cause": "card",
                "at": "2026-11-09T04:01:00+00:00",
            }
        ],
        "fills": [
            {
                "client_order_id": ORDER,
                "price": "2650.5",
                "size_contracts": filled,
                "fee_paise": 1234,
                "liquidity": "taker",
                "ts": "2026-11-09T04:01:05+00:00",
            }
        ],
        "card": {
            "source_kind": source,
            "owner_kind": owner,
            "side": "long",
            "max_loss_paise": 50_000,
            "approval_kind": approval,
            "approved_at": "2026-11-09T04:00:30+00:00",
        }
        if card
        else None,
        "card_body": {"sentence": "Buy Gold with a stop below."},
        "receipt": {
            "user_words": words,
            "approval_kind": approval,
            "created_at": "2026-11-09T04:00:31+00:00",
        }
        if card
        else None,
        "risk_checks": [
            {
                "phase": "card_build",
                "passed": True,
                "results": [
                    {"check": 4, "passed": True, "message": "Margin spare 24%.", "values": {}}
                ],
            }
        ],
        "audit": [],
        "nudges": [],
        "position": position
        or {"realised_paise": 0, "unrealised_paise": -1234, "closed": False, "protected": True},
    }


@pytest.mark.parametrize(
    ("source", "owner", "approval", "needle"),
    [
        ("manual", "manual", "tap", "tap"),
        ("chart", "manual", "tap", "tap"),
        ("rules", "manual", "mandate", "mandate"),
        ("agent", "agent", "tap", "thesis agent"),
        ("strategy", "strategy_run", "tap", "strategy"),
    ],
)
def test_every_mode_gives_all_seven_sections_in_order(
    source: str, owner: str, approval: str, needle: str
) -> None:
    trace = build_trace(doc(source=source, owner=owner, approval=approval))
    assert [s["title"] for s in trace["sections"]] == list(SECTIONS)
    assert needle in " ".join(trace["sections"][0]["lines"]).lower()
    assert trace["cause_recorded"] is True
    for section in trace["sections"][:3]:
        assert section["lines"]


def test_a_refused_stop_move_does_not_leak_into_the_entrys_own_checks() -> None:
    d = doc()
    d["risk_checks"].append(
        {
            "phase": "pre_send",
            "passed": False,
            "results": [
                {
                    "check": 2,
                    "name": "size_and_per_trade_limit",
                    "passed": False,
                    "message": "That stop would risk ₹794 on this trade; your limit is ₹500.",
                    "values": {"new_loss_paise": "79400", "per_trade_limit_paise": "50000"},
                }
            ],
        }
    )
    d["risk_checks"].append(
        {
            "phase": "card_build",
            "passed": True,
            "results": [
                {"check": 0, "name": "stop_closer_never_blocked", "passed": True, "values": {}}
            ],
        }
    )
    lines = build_trace(d)["sections"][3]["lines"]
    assert lines == ["Check 4: passed. Margin spare 24%. (card build)"]


def test_his_own_words_come_first_when_he_typed_a_rule() -> None:
    trace = build_trace(doc(source="rules", words="buy gold if it dips 1%"))
    assert "buy gold if it dips 1%" in trace["sections"][0]["lines"][-1]


def test_entry_stop_and_target_share_one_page() -> None:
    lines = build_trace(doc())["sections"][4]["lines"]
    text = "\n".join(lines)
    assert ORDER in text and ORDER + "-S" in text and ORDER + "-T" in text


def test_a_partly_filled_entry_says_so() -> None:
    lines = build_trace(doc(filled=2))["sections"][4]["lines"]
    assert any("Filled 2 of 3 contracts." in line for line in lines)


def test_missing_cause_still_loads_and_says_so() -> None:
    trace = build_trace(doc(card=False, transitions=[]))
    assert trace["cause_recorded"] is False
    assert trace["sections"][0]["lines"] == ["Cause not recorded"]
    assert len(trace["sections"]) == 7


def test_a_stop_button_close_names_its_time_in_ist() -> None:
    trace = build_trace(
        doc(
            card=False,
            transitions=[
                {
                    "client_order_id": ORDER,
                    "from_state": "filled",
                    "to_state": "cancelled",
                    "cause": "stop_button",
                    "at": "2026-11-09T08:32:00+00:00",
                }
            ],
        )
    )
    assert trace["sections"][0]["lines"] == ["Closed by STOP at 14:02."]


def test_the_rupee_result_is_the_position_result_to_the_paise() -> None:
    open_ = build_trace(doc())
    assert open_["result_paise"] == -1234
    assert any("-₹12.34" in line for line in open_["sections"][6]["lines"])
    closed = build_trace(
        doc(
            position={
                "realised_paise": 98765,
                "unrealised_paise": 0,
                "closed": True,
                "protected": True,
            }
        )
    )
    assert closed["result_paise"] == 98765
    assert any("₹987.65" in line for line in closed["sections"][6]["lines"])


def _close_doc(cause: str) -> dict[str, Any]:
    """A close order's trace: no card, no approval, its own transitions."""
    d = doc(card=False, transitions=[])
    close_id = str(uuid4())
    d["order_id"] = close_id
    d["orders"] = [
        {
            "id": close_id,
            "client_order_id": "FT-1124-0050-C",
            "role": "close",
            "side": "short",
            "order_type": "market",
            "size_contracts": 3,
            "filled_contracts": 3,
            "instrument": "Gold",
            "created_at": "2026-11-09T08:30:00+00:00",
        }
    ]
    d["transitions"] = [
        {
            "client_order_id": "FT-1124-0050-C",
            "from_state": None,
            "to_state": state,
            "cause": cause,
            "at": "2026-11-09T08:32:00+00:00",
        }
        for state in ("checked", "approved", "sent")
    ]
    return d


def test_a_close_by_his_own_tap_says_so() -> None:
    """User testing: a manual close showed "Cause not recorded" three times."""
    trace = build_trace(_close_doc("tap"))
    assert trace["cause_recorded"] is True
    assert trace["sections"][0]["lines"] == ["You closed this yourself at 14:02."]
    assert "Cause not recorded" not in str(trace["sections"][1:3])


def test_close_everything_says_so() -> None:
    trace = build_trace(_close_doc("stop_all"))
    assert trace["cause_recorded"] is True
    assert trace["sections"][0]["lines"] == ["Closed with Close everything at 14:02."]


def test_stop_moves_are_on_the_timeline_with_their_rupees() -> None:
    d = doc()
    d["audit"] = [
        {
            "action": "stop.moved",
            "subject_kind": "order",
            "subject_id": ORDER + "-S",
            "ts": "2026-11-09T05:00:00+00:00",
            "inputs": {
                "from": "3774",
                "to": "3780",
                "previous_at_risk_paise": 49_100,
                "at_risk_paise": 40_300,
                "verdict": "passed",
                "direction": "tightened",
            },
        },
        {
            "action": "stop.move_refused",
            "subject_kind": "order",
            "subject_id": ORDER + "-S",
            "ts": "2026-11-09T05:10:00+00:00",
            "inputs": {
                "from": "3780",
                "to": "3000",
                "previous_at_risk_paise": 40_300,
                "at_risk_paise": 390_500,
                "verdict": "refused",
                "direction": "widened",
                "reason_code": "STOP_MOVE_BLOCKED",
            },
        },
    ]
    trace = build_trace(d)
    text = "\n".join(trace["sections"][4]["lines"])
    assert "Stop moved from 3774 to 3780: at risk ₹491 to ₹403." in text
    assert "Stop move to 3000 refused: it would have risked ₹3,905." in text
    assert trace["stop_moves"] == [
        {
            "at": "2026-11-09T05:00:00+00:00",
            "from_price": "3774",
            "to_price": "3780",
            "previous_at_risk_paise": 49_100,
            "at_risk_paise": 40_300,
            "verdict": "passed",
        },
        {
            "at": "2026-11-09T05:10:00+00:00",
            "from_price": "3780",
            "to_price": "3000",
            "previous_at_risk_paise": 40_300,
            "at_risk_paise": 390_500,
            "verdict": "refused",
        },
    ]


def test_the_final_result_is_the_net_after_both_fees_and_funding() -> None:
    """User testing: preview "-₹5.07", why page "-₹0.90" - the gross price move."""
    closed = build_trace(
        doc(
            position={
                "realised_paise": -90,
                "fees_paise": 834,
                "gst_paise": 150,
                "funding_paise": 12,
                "unrealised_paise": 0,
                "closed": True,
                "protected": False,
            }
        )
    )
    assert closed["result_paise"] == -1086
    lines = closed["sections"][6]["lines"]
    assert lines[0] == "Final result: -₹10.86."
    assert "Price move -₹0.90, fees and GST ₹9.84, funding ₹0.12." in lines


def test_the_venue_is_never_named() -> None:
    d = doc()
    d["risk_checks"][0]["results"][0]["message"] = "Delta Exchange price is stale."
    text = str(build_trace(d))
    assert "delta" not in text.lower()


def test_no_section_text_can_come_from_a_model() -> None:
    src = Path(why.__file__).read_text(encoding="utf-8")
    for banned in ("model_gateway", "fortitude_agent", "ai_calls", "anthropic"):
        assert banned not in src


def test_the_readout_is_one_statement() -> None:
    sql = re.sub(r"--[^\n]*", "", TRACE_SQL).strip()
    assert ";" not in sql
    for table in ("trade_cards", "orders", "order_transitions", "audit_events"):
        assert table in sql
    assert sql.lower().startswith("with")


# --- over HTTP --------------------------------------------------------------


async def _trader(w: World) -> tuple[Any, dict[str, str], UUID]:
    admin = w.store.add_user(email="founder@example.com", role="admin")
    ah = await sign_in(w, w.client, "founder@example.com")
    client, th = await invite_and_sign_in(w, ah, w.client)
    await finish_onboarding(client, th)
    uid = next(u.id for u in w.store.state.users.values() if u.email == "ravi@example.com")
    assert admin
    return client, th, uid


async def test_the_page_runs_one_query_and_records_that_it_was_opened(world: World) -> None:
    client, _, uid = await _trader(world)
    world.store.state.r.traces[(uid, ORDER)] = {**doc(source="chart"), "order_id": str(uuid4())}
    reply = await client.get(f"/v1/orders/{ORDER}/why")
    assert reply.status_code == 200, reply.text
    assert [s["title"] for s in reply.json()["sections"]] == list(SECTIONS)
    assert world.store.state.r.queries.count("order_trace") == 1
    opened = [e for e in world.store.state.events if e["name"] == "why_opened"]
    assert len(opened) == 1 and opened[0]["mode"] == "chart"


async def test_another_traders_order_and_a_made_up_one_are_the_same_not_found(
    world: World,
) -> None:
    client, _, _ = await _trader(world)
    other = uuid4()
    world.store.state.r.traces[(other, ORDER)] = doc()
    mine = await client.get(f"/v1/orders/{ORDER}/why")
    nothing = await client.get("/v1/orders/FT-0000-0000/why")
    assert mine.status_code == nothing.status_code == 404
    assert mine.json() == nothing.json()


async def test_signed_out_gets_no_trace(world: World) -> None:
    assert (await world.client.get(f"/v1/orders/{ORDER}/why")).status_code == 401


def test_fees_total_matches_the_result_when_gst_is_charged() -> None:
    closed = {
        "realised_paise": 10_000,
        "unrealised_paise": 0,
        "closed": True,
        "protected": False,
        "fees_paise": 1234,
        "gst_paise": 222,
        "funding_paise": 0,
    }
    trace = build_trace(doc(position=closed))
    fills = trace["sections"][5]["lines"]
    result = " ".join(trace["sections"][6]["lines"])
    total = why._rs(1234 + 222)
    assert fills[-1] == f"Fees so far: {total}, with {why._rs(222)} of it GST."
    assert total in result


def test_fees_total_without_gst_is_the_sum_of_the_fills() -> None:
    trace = build_trace(doc())
    assert trace["sections"][5]["lines"][-1] == f"Fees so far: {why._rs(1234)}."


def test_a_runs_trade_names_the_strategy_and_who_placed_it() -> None:
    asked = doc(source="strategy", owner="strategy_run", approval="tap")
    asked["run"] = {"name": "Gold trend", "noun": "strategy"}
    line = build_trace(asked)["sections"][0]["lines"][0]
    assert line == "Your strategy Gold trend suggested this and you approved it."
    alone = doc(source="rules", owner="strategy_run", approval="mandate")
    alone["run"] = {"name": "Dip buyer", "noun": "rule"}
    line = build_trace(alone)["sections"][0]["lines"][0]
    assert line.startswith("Your rule Dip buyer placed this by itself")
