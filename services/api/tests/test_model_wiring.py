"""The api's model wiring: the bridge turns on the rule read-back, and spend is counted.

No network: the bridge is a ``RecordingProvider`` behind the same ``ApiModel`` face.
"""

from __future__ import annotations

import json

from api_helpers import World, world  # noqa: F401
from test_kisa import FakeModel
from trader_helpers import trader

from fortitude_api.main import wire_model
from fortitude_api.model_port import ApiModel, BridgeRules
from fortitude_api.rules_port import UnavailableRules
from fortitude_core.timeutil import trading_day
from fortitude_rules.testing import model_case, model_reply


def test_without_a_token_the_api_has_no_model_and_rules_stay_off(world: World) -> None:  # noqa: F811
    wire_model(world.ctx, {})
    assert not world.ctx.model.available
    assert isinstance(world.ctx.rules, UnavailableRules)


def test_with_a_token_the_rules_port_is_the_composer(world: World) -> None:  # noqa: F811
    wire_model(world.ctx, {"MODEL_BRIDGE_TOKEN": "t"})
    assert world.ctx.model.available
    assert isinstance(world.ctx.rules, BridgeRules)


async def test_a_plain_words_rule_reads_back_through_the_bridge(world: World) -> None:  # noqa: F811
    client, th, uid = await trader(world)
    model = FakeModel(model_reply([model_case(stop="2", label="Buy the dip")]))
    world.ctx.model = model  # type: ignore[assignment]
    world.ctx.rules = BridgeRules(world.ctx.store, model, world.ctx.clock)  # type: ignore[arg-type]
    r = await client.post(
        "/v1/rules/readback",
        json={"text": "Buy gold when it falls 2% in a day, stop 2% below"},
        headers=th,
    )
    assert r.status_code == 200, r.text
    assert r.json()["cases"], r.json()
    # His words reached the model; nothing else he did not type.
    prompt = model.provider_.requests[0]["prompt"]
    assert "Buy gold when it falls 2% in a day" in prompt
    assert model.provider_.requests[0]["tools"] == []
    # And the call is on his day's bill.
    day = trading_day(world.ctx.now())
    assert world.store.state.ai.costs[(uid, day)] == model.provider_.cost_paise
    assert world.store.state.ai.calls[0][1].task == "rules_parse"


async def test_a_rule_read_that_the_model_cannot_answer_is_a_sentence(world: World) -> None:  # noqa: F811
    client, th, _ = await trader(world)
    model = FakeModel("not json", "still not json")
    world.ctx.model = model  # type: ignore[assignment]
    world.ctx.rules = BridgeRules(world.ctx.store, model, world.ctx.clock)  # type: ignore[arg-type]
    r = await client.post("/v1/rules/readback", json={"text": "buy gold on a dip"}, headers=th)
    assert r.status_code in (422, 503)
    assert "not json" not in r.text
    assert json.loads(r.text)["error"]["message"] == "Couldn't read that. Try rephrasing."


def test_api_model_names_tiers_not_model_ids() -> None:
    assert set(ApiModel().model_ids.values()) == {"small", "large"}


# --- the research answer (D6) ----------------------------------------------------


def _news(w: World) -> None:
    from fortitude_api.news_port import WorkerNews
    from fortitude_worker.research.cache import ResearchCache
    from fortitude_worker.research.testing import gold_calendar, gold_market, gold_news

    async def none() -> None:
        return None

    w.ctx.news = WorkerNews(
        gold_news(), gold_market(), gold_calendar(), none, none, ResearchCache(w.ctx.clock)
    )


async def test_without_the_bridge_the_research_answer_says_so(world: World) -> None:  # noqa: F811
    client, th, _ = await trader(world)
    _news(world)
    r = await client.post("/v1/research/XAUTUSD/ask", json={"question": "why?"}, headers=th)
    assert r.status_code == 503


async def test_a_research_tip_is_declined_and_kept_in_his_history(world: World) -> None:  # noqa: F811
    client, th, uid = await trader(world)
    _news(world)
    model = FakeModel()
    world.ctx.model = model  # type: ignore[assignment]
    r = await client.post(
        "/v1/research/XAUTUSD/ask", json={"question": "Should I buy gold now?"}, headers=th
    )
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "declined"
    assert model.provider_.requests == []
    kept = world.store.state.ai.answers
    assert len(kept) == 1 and kept[0]["user_id"] == uid and kept[0]["instrument"] == "XAUTUSD"


async def test_a_research_answer_the_model_garbles_abstains(world: World) -> None:  # noqa: F811
    client, th, _ = await trader(world)
    _news(world)
    model = FakeModel("nonsense", "nonsense")
    world.ctx.model = model  # type: ignore[assignment]
    r = await client.post(
        "/v1/research/XAUTUSD/ask", json={"question": "Why did gold move?"}, headers=th
    )
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "abstained"
    assert "nonsense" not in r.text
