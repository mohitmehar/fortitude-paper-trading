"""Plain-words rules: the read-back (S20) and a saved rule's results (S21)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

import pytest
from api_helpers import World
from trader_helpers import NOW, seed_gold, trader

from fortitude_api.store_trader import BacktestRow, RuleRow, RuleVersionRow
from fortitude_rules.draft import Draft, DraftCase, Unsupported
from fortitude_rules.vocabulary import Reason


class FakeRules:
    def __init__(self, draft: Draft) -> None:
        self.draft = draft
        self.seen: list[tuple[UUID, str, str | None]] = []

    async def read(self, user_id: UUID, text: str, instrument: str | None) -> Draft:
        self.seen.append((user_id, text, instrument))
        return self.draft


def case(*, amber: frozenset[str] = frozenset()) -> DraftCase:
    return DraftCase(
        id="c1",
        label="Buy the dip",
        direction="long",
        entry=({"type": "price_change", "op": "<=", "pct": "2", "window_hours": 24},),
        stop_pct=Decimal(2),
        risk_paise=50_000,
        amber=amber,
    )


def draft(**kw: Any) -> Draft:
    return Draft(instrument="GOLD", cases=(case(),), **kw)


async def _post(world: World, d: Draft, **body: Any) -> Any:
    client, th, _ = await trader(world)
    world.ctx.rules = FakeRules(d)  # type: ignore[assignment]
    return await client.post(
        "/v1/rules/readback", json={"text": "buy gold after a dip", **body}, headers=th
    )


async def test_a_good_rule_reads_back_with_its_stop_and_can_be_confirmed(world: World) -> None:
    r = await _post(world, draft())
    assert r.status_code == 200, r.text
    b = r.json()
    assert b["can_confirm"] is True and b["amber_count"] == 0
    kinds = [line["kind"] for line in b["cases"][0]["lines"]]
    assert kinds[0] == "when" and "stop" in kinds
    assert b["supported_summary"]


async def test_amber_values_stay_marked_and_block_confirm(world: World) -> None:
    r = await _post(world, Draft(instrument="GOLD", cases=(case(amber=frozenset({"stop"})),)))
    b = r.json()
    assert b["can_confirm"] is False and b["amber_count"] == 1
    assert any(line["amber"] for line in b["cases"][0]["lines"])


async def test_a_rule_without_a_stop_is_a_refusal_not_a_draft(world: World) -> None:
    d = Draft(
        instrument="GOLD",
        cases=(case(),),
        unsupported=(Unsupported(Reason.NO_STOP_POSSIBLE, quote="no stop"),),
    )
    b = (await _post(world, d)).json()
    assert b["cases"] == [] and b["can_confirm"] is False
    assert b["refusal"]["reason"] == "NO_STOP_POSSIBLE"
    assert "stop" in b["refusal"]["message"]


async def test_a_case_that_somehow_lost_its_stop_line_is_refused(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    from fortitude_api import rules
    from fortitude_rules import readback as rb

    real = rb.compile_readback

    def stripped(d: Draft, *, acknowledged: bool = False) -> dict[str, Any]:
        doc = real(d, acknowledged=acknowledged)
        for c in doc["cases"]:
            c["lines"] = [line for line in c["lines"] if line["kind"] != "stop"] + [
                {"kind": "target", "text": "x", "amber": False, "value_ref": "c1.t"}
            ]
        return doc

    monkeypatch.setattr(rules, "compile_readback", stripped)
    b = (await _post(world, draft())).json()
    assert b["cases"] == [] and b["can_confirm"] is False and "refusal" in b


async def test_without_a_composer_the_answer_is_a_plain_unavailable(world: World) -> None:
    client, th, _ = await trader(world)
    r = await client.post("/v1/rules/readback", json={"text": "buy gold"}, headers=th)
    assert r.status_code == 503
    assert r.json()["error"]["code"] == "rules_unavailable"


async def test_empty_text_is_refused(world: World) -> None:
    assert (await _post(world, draft(), text="   ")).status_code == 422


async def test_an_unknown_instrument_is_refused(world: World) -> None:
    assert (await _post(world, draft(), instrument="bitcoin")).status_code == 422


# --- S21 -----------------------------------------------------------------------


def _block(label: str, trades: int, wins: int, net: int) -> dict[str, Any]:
    return {
        "case_id": label,
        "label": label,
        "trades": trades,
        "wins": wins,
        "net_pnl_paise": net,
        "worst_month_paise": -40_000,
        "deepest_fall_paise": 90_000,
        "avg_hold_days": "3.4",
        "notes": ["Too few trades to judge."] if 0 < trades < 10 else [],
    }


def _seed_rule(
    world: World,
    uid: UUID,
    *,
    outcome: str | None = "passed",
    age_days: int = 1,
    name: str = "Dip",
    running: bool = True,
) -> UUID:
    rid, v1, v2 = uuid4(), uuid4(), uuid4()
    now = datetime(2026, 11, 8, tzinfo=UTC)
    spec = {"instrument": "GOLD", "name": name}
    versions = [
        RuleVersionRow(
            v2,
            2,
            spec,
            {},
            [
                {
                    "kind": "changed",
                    "where": "Dip / stop",
                    "before": "2%",
                    "after": "3%",
                    "text": "Changed: Dip / stop: 2% -> 3%",
                }
            ],
            "user",
            now,
            running,
        ),
        RuleVersionRow(v1, 1, spec, {}, None, "user", now - timedelta(days=3), False),
    ]
    world.store.state.t.rules[rid] = (uid, RuleRow(rid, name, "plain_words", now), versions)
    if outcome:
        rob: dict[str, Any] = {
            "outcome": outcome,
            "reasons": ["Did not pass: Not enough trades (4 of 30)"] if outcome != "passed" else [],
            "robustness_lines": ["0 of 1,000 reshuffles x", "50 of 1,000 resamples y"],
            "computed_at": (NOW - timedelta(days=age_days)).isoformat(),
            "thresholds": {"stale_after_days": 35},
        }
        world.store.state.t.backtests[v2] = BacktestRow(
            uuid4(),
            v2,
            {
                "total": _block("Dip", 24, 14, 600_000),
                "cases": [_block("c1", 24, 14, 600_000), _block("c2", 0, 0, 0)],
                "source_tag": "price history",
            },
            rob,
            datetime(2023, 11, 4, tzinfo=UTC),
            datetime(2026, 11, 4, tzinfo=UTC),
            now,
            2,
            "lab-1.0.0",
        )
    return rid


async def test_a_saved_rule_shows_whole_and_per_case_figures(world: World) -> None:
    client, _, uid = await trader(world)
    rid = _seed_rule(world, uid)
    b = (await client.get(f"/v1/rules/{rid}")).json()
    assert b["whole"]["return_paise"] == 600_000 and b["whole"]["skipped_signals"] == 2
    assert b["whole"]["win_rate"] == "14 of 24 trades made money"
    assert [c["trades"] for c in b["cases"]] == [24, 0]
    assert b["gate_status"] == "passed" and b["can_run_on_paper"] is True
    assert b["robustness_lines"]
    assert "never triggered" in b["never_triggered"]
    assert b["versions"][0]["running"] is True
    assert b["versions"][0]["changes"][0]["text"].startswith("Changed")
    assert b["versions"][1]["gate_status"] == "not_run"


async def test_a_failing_or_stale_rule_cannot_run(world: World) -> None:
    client, _, uid = await trader(world)
    failed = _seed_rule(world, uid, outcome="did_not_pass")
    b = (await client.get(f"/v1/rules/{failed}")).json()
    assert b["can_run_on_paper"] is False and b["run_block_reason"].startswith("Did not pass.")
    assert b["robustness_lines"] == []
    stale = _seed_rule(world, uid, age_days=40)
    b = (await client.get(f"/v1/rules/{stale}")).json()
    assert b["gate_status"] == "stale" and b["can_run_on_paper"] is False
    none = _seed_rule(world, uid, outcome=None)
    b = (await client.get(f"/v1/rules/{none}")).json()
    assert b["whole"] is None and b["run_block_reason"].startswith("Run the backtest")


async def test_a_failed_gate_says_did_not_pass_once_as_a_sentence(world: World) -> None:
    # The lab stores "Did not pass: <why>"; the screen showed "Did not pass. Did
    # not pass: <why>" with no full stop (GAPS rule.html P2-5).
    client, _, uid = await trader(world)
    failed = _seed_rule(world, uid, outcome="did_not_pass")
    b = (await client.get(f"/v1/rules/{failed}")).json()
    assert b["run_block_reason"] == "Did not pass. Not enough trades (4 of 30)."


async def test_another_traders_rule_is_not_found(world: World) -> None:
    client, _, _ = await trader(world)
    rid = _seed_rule(world, uuid4())
    assert (await client.get(f"/v1/rules/{rid}")).status_code == 404


# --- the list (S20) ------------------------------------------------------------


async def test_his_rules_are_listed_with_their_newest_version(world: World) -> None:
    client, _, uid = await trader(world)
    first = _seed_rule(world, uid)
    second = _seed_rule(world, uid, outcome=None, name="RSI silver", running=False)
    _seed_rule(world, uuid4(), name="Another trader")
    r = await client.get("/v1/rules")
    assert r.status_code == 200, r.text
    rules = r.json()["rules"]
    assert {x["rule_id"] for x in rules} == {str(first), str(second)}
    mine = next(x for x in rules if x["rule_id"] == str(first))
    assert mine["name"] == "Dip" and mine["instrument"] == "Gold"
    assert mine["version"] == 2 and mine["gate_status"] == "passed" and mine["running"] is True
    other = next(x for x in rules if x["rule_id"] == str(second))
    assert other["gate_status"] == "not_run" and other["running"] is False
    assert other["can_run_on_paper"] is False
    assert other["run_block_reason"].startswith("Run the backtest")


async def test_a_listed_rule_says_how_many_cases_and_which_bars_it_reads(world: World) -> None:
    client, _, _, r = await _save(world, draft())
    rules = (await client.get("/v1/rules")).json()["rules"]
    mine = next(x for x in rules if x["rule_id"] == r.json()["rule_id"])
    assert mine["cases"] == 1 and mine["timeframe"] == "daily"
    assert mine["run_status"] is None


async def test_a_bare_spec_lists_no_case_count_rather_than_zero(world: World) -> None:
    client, _, uid = await trader(world)
    _seed_rule(world, uid)
    (mine,) = (await client.get("/v1/rules")).json()["rules"]
    assert mine["cases"] is None and mine["timeframe"] is None


async def test_an_empty_list_is_an_empty_list(world: World) -> None:
    client, _, _ = await trader(world)
    assert (await client.get("/v1/rules")).json()["rules"] == []


async def test_the_list_carries_what_the_parser_can_read(world: World) -> None:
    # S20's "What I can read today" is the parser's own sentence, not a second
    # list in the web app that could drift from it.
    from fortitude_rules.vocabulary import SUPPORTED_SUMMARY

    client, _, _ = await trader(world)
    assert (await client.get("/v1/rules")).json()["supported_summary"] == SUPPORTED_SUMMARY


# --- saving (P2, P3) -----------------------------------------------------------


async def _post_save(world: World, client: Any, th: dict[str, str], d: Draft, **body: Any) -> Any:
    world.ctx.rules = FakeRules(d)  # type: ignore[assignment]
    return await client.post("/v1/rules", json={"text": "buy gold after a dip", **body}, headers=th)


async def _save(world: World, d: Draft, **body: Any) -> Any:
    client, th, uid = await trader(world)
    return client, th, uid, await _post_save(world, client, th, d, **body)


async def test_saving_a_confirmed_rule_makes_version_one(world: World) -> None:
    _, _, uid, r = await _save(world, draft())
    assert r.status_code == 200, r.text
    b = r.json()
    assert b["version"] == 1 and b["name"] == "My rule" and b["instrument"] == "Gold"
    saved = world.store.state.t.rules[UUID(b["rule_id"])]
    assert saved[0] == uid and saved[1].origin == "plain_words"
    version = saved[2][0]
    assert version.version == 1 and version.created_by == "user"
    assert version.spec["instrument"] == "GOLD" and version.spec["timeframe"] == "1d"
    assert version.risk_per_case == {"c1": 50_000}
    assert version.diff in (None, [])
    assert "rule.version_created" in [a["action"] for a in world.store.state.audit]
    assert any(e["name"] == "rule_confirmed" for e in world.store.state.events)


async def test_a_saved_rule_reads_back_from_its_stored_spec(world: World) -> None:
    # S21's "How I read it": code renders the saved version's cards from the
    # spec and the risk he confirmed. No stored parse, nothing amber (rule 3).
    client, _, _, r = await _save(world, draft())
    b = (await client.get(f"/v1/rules/{r.json()['rule_id']}")).json()
    rb = b["readback"]
    assert rb["instrument"] == "Gold" and rb["timeframe"] == "daily"
    assert [c["label"] for c in rb["cases"]] == ["Buy the dip"]
    texts = [ln["text"] for ln in rb["cases"][0]["lines"]]
    assert texts[0].startswith("When ") and any(t.startswith("Stop 2%") for t in texts)
    assert any("₹500" in t for t in texts)
    assert not any(ln["amber"] for ln in rb["cases"][0]["lines"])


async def test_a_rule_whose_spec_cannot_be_read_back_says_none(world: World) -> None:
    client, _, uid = await trader(world)
    rid = _seed_rule(world, uid)  # a bare spec, no cases
    assert (await client.get(f"/v1/rules/{rid}")).json()["readback"] is None


async def test_an_unconfirmed_amber_value_is_not_saved(world: World) -> None:
    d = Draft(instrument="GOLD", cases=(case(amber=frozenset({"stop"})),))
    _, _, _, r = await _save(world, d)
    assert r.status_code == 422
    assert "amber" in r.json()["error"]["message"].lower()
    assert world.store.state.t.rules == {}


async def test_an_amber_value_confirmed_in_the_request_is_the_value_saved(world: World) -> None:
    d = Draft(instrument="GOLD", cases=(case(amber=frozenset({"stop"})),))
    _, _, _, r = await _save(world, d, confirm=[{"case_id": "c1", "field": "stop", "value": "1.8"}])
    assert r.status_code == 200, r.text
    rule = world.store.state.t.rules[UUID(r.json()["rule_id"])]
    assert rule[2][0].spec["cases"][0]["stop"] == {"pct_from_entry": "1.8"}


async def test_an_amber_value_confirmed_as_shown_keeps_its_figure(world: World) -> None:
    d = Draft(instrument="GOLD", cases=(case(amber=frozenset({"stop"})),))
    _, _, _, r = await _save(world, d, confirm=[{"case_id": "c1", "field": "stop"}])
    assert r.status_code == 200, r.text
    rule = world.store.state.t.rules[UUID(r.json()["rule_id"])]
    assert rule[2][0].spec["cases"][0]["stop"] == {"pct_from_entry": "2"}


async def test_one_tap_on_a_condition_line_settles_every_amber_inside_it(world: World) -> None:
    """A card line covers a whole condition, so its ``value_ref`` has no parameter.

    The line for ``entry.0`` is amber because the period is a default he did not
    state. Confirming it as shown has to reach ``entry.0.period``, which is the
    only field ``editing.set_value`` will take.
    """
    rsi = DraftCase(
        id="c1",
        label="Buy oversold silver",
        direction="long",
        entry=({"type": "rsi", "period": 14, "op": "<", "level": 30},),
        stop_pct=Decimal(2),
        risk_paise=50_000,
        amber=frozenset({"entry.0.period"}),
    )
    _, _, _, r = await _save(
        world,
        Draft(instrument="GOLD", cases=(rsi,)),
        confirm=[{"case_id": "c1", "field": "entry.0"}],
    )
    assert r.status_code == 200, r.text
    rule = world.store.state.t.rules[UUID(r.json()["rule_id"])]
    assert rule[2][0].spec["cases"][0]["entry"]["all_of"][0]["period"] == 14


async def test_a_condition_left_amber_still_blocks_the_save(world: World) -> None:
    rsi = DraftCase(
        id="c1",
        label="Buy oversold silver",
        direction="long",
        entry=({"type": "rsi", "period": 14, "op": "<", "level": 30},),
        stop_pct=Decimal(2),
        risk_paise=50_000,
        amber=frozenset({"entry.0.period"}),
    )
    _, _, _, r = await _save(world, Draft(instrument="GOLD", cases=(rsi,)))
    assert r.status_code == 422 and world.store.state.t.rules == {}


async def test_a_rule_with_no_stop_is_never_saved(world: World) -> None:
    d = Draft(
        instrument="GOLD",
        cases=(case(),),
        unsupported=(Unsupported(Reason.NO_STOP_POSSIBLE, quote="no stop"),),
    )
    _, _, _, r = await _save(world, d)
    assert r.status_code == 422 and "stop" in r.json()["error"]["message"]
    assert world.store.state.t.rules == {}


async def test_a_stop_outside_what_a_rule_can_use_is_refused_in_plain_words(world: World) -> None:
    d = Draft(instrument="GOLD", cases=(case(amber=frozenset({"stop"})),))
    _, _, _, r = await _save(world, d, confirm=[{"case_id": "c1", "field": "stop", "value": "30"}])
    assert r.status_code == 422 and r.json()["error"]["message"] == "Stops go up to 20% away."
    assert world.store.state.t.rules == {}


async def test_a_dropped_part_must_be_acknowledged_before_the_rule_is_saved(world: World) -> None:
    d = Draft(
        instrument="GOLD",
        cases=(case(),),
        unsupported=(Unsupported(Reason.TIME_OR_SESSION_NOT_YET, quote="on Mondays"),),
    )
    client, th, _, r = await _save(world, d)
    assert r.status_code == 422 and "not covered" in r.json()["error"]["message"]
    assert world.store.state.t.rules == {}
    ok = await _post_save(world, client, th, d, acknowledged=True)
    assert ok.status_code == 200, ok.text


async def test_a_name_he_already_used_is_refused(world: World) -> None:
    client, th, _, first = await _save(world, draft())
    assert first.status_code == 200, first.text
    again = await client.post("/v1/rules", json={"text": "buy gold after a dip"}, headers=th)
    assert again.status_code == 409
    assert len(world.store.state.t.rules) == 1
    named = await client.post(
        "/v1/rules", json={"text": "buy gold after a dip", "name": "Second rule"}, headers=th
    )
    assert named.status_code == 200, named.text
    assert len(world.store.state.t.rules) == 2


async def test_saving_without_a_composer_is_a_plain_unavailable(world: World) -> None:
    client, th, _ = await trader(world)
    r = await client.post("/v1/rules", json={"text": "buy gold"}, headers=th)
    assert r.status_code == 503 and r.json()["error"]["code"] == "rules_unavailable"
    assert world.store.state.t.rules == {}


async def test_empty_text_is_refused_by_the_save_too(world: World) -> None:
    _, _, _, r = await _save(world, draft(), text="  ")
    assert r.status_code == 422


# --- versions (P3) -------------------------------------------------------------


def _wider_stop() -> Draft:
    return Draft(
        instrument="GOLD",
        cases=(
            DraftCase(
                id="c1",
                label="Buy the dip",
                direction="long",
                entry=({"type": "price_change", "op": "<=", "pct": "2", "window_hours": 24},),
                stop_pct=Decimal(3),
                risk_paise=50_000,
            ),
        ),
    )


async def test_an_edit_makes_the_next_version_with_a_diff(world: World) -> None:
    client, th, _, first = await _save(world, draft())
    rid = first.json()["rule_id"]
    world.ctx.rules = FakeRules(_wider_stop())  # type: ignore[assignment]
    r = await client.post(
        f"/v1/rules/{rid}/versions", json={"text": "make the stop 3%"}, headers=th
    )
    assert r.status_code == 200, r.text
    b = r.json()
    assert b["version"] == 2 and b.get("no_change") is not True
    assert b["changes"] and b["changes"][0]["kind"] == "changed"
    versions = world.store.state.t.rules[UUID(rid)][2]
    assert [v.version for v in versions] == [2, 1]
    assert "rule.version_created" in [a["action"] for a in world.store.state.audit]


async def test_an_identical_rule_makes_no_new_version(world: World) -> None:
    client, th, _, first = await _save(world, draft())
    rid = first.json()["rule_id"]
    r = await client.post(
        f"/v1/rules/{rid}/versions", json={"text": "buy gold after a dip"}, headers=th
    )
    assert r.status_code == 200, r.text
    assert r.json()["no_change"] is True and r.json()["version"] == 1
    assert len(world.store.state.t.rules[UUID(rid)][2]) == 1


async def test_a_new_version_leaves_the_running_one_alone(world: World) -> None:
    client, th, _ = await trader(world)
    seed_gold(world)
    world.ctx.rules = FakeRules(draft())  # type: ignore[assignment]
    rid = (
        await client.post("/v1/rules", json={"text": "buy gold after a dip"}, headers=th)
    ).json()["rule_id"]
    v1 = world.store.state.t.rules[UUID(rid)][2][0].id
    world.store.state.t.backtests[v1] = _passed_backtest(v1)
    on = await client.post(
        f"/v1/rules/{rid}/switch-on", json={"budget_rupees": 10_000, "confirm": True}, headers=th
    )
    assert on.status_code == 200, on.text
    assert world.store.state.t.runs[0]["strategy_version_id"] == v1
    world.ctx.rules = FakeRules(_wider_stop())  # type: ignore[assignment]
    second = await client.post(
        f"/v1/rules/{rid}/versions", json={"text": "make the stop 3%"}, headers=th
    )
    assert second.status_code == 200 and second.json()["version"] == 2
    # Principle 17: the run still holds the version he switched on.
    assert world.store.state.t.runs[0]["strategy_version_id"] == v1
    assert "switch" in second.json()["message"].lower()


# --- asking for a backtest -----------------------------------------------------


async def test_a_backtest_is_asked_for_once_and_carries_the_version(world: World) -> None:
    client, th, uid = await trader(world)
    rid = _seed_rule(world, uid, outcome=None)
    version_id = world.store.state.t.rules[rid][2][0].id
    r = await client.post(f"/v1/rules/{rid}/backtest", json={}, headers=th)
    assert r.status_code == 200, r.text
    assert r.json()["queued"] is True and r.json()["version"] == 2
    job = world.store.state.t.jobs[0]
    assert job["kind"] == "rule_backtest" and job["queue"] == "backtest"
    assert job["payload"] == {"version_id": str(version_id)} and job["user_id"] == uid
    again = await client.post(f"/v1/rules/{rid}/backtest", json={}, headers=th)
    assert again.status_code == 200 and again.json()["queued"] is False
    assert len(world.store.state.t.jobs) == 1
    assert "rule.backtest_requested" in [a["action"] for a in world.store.state.audit]


async def test_a_version_he_does_not_have_cannot_be_backtested(world: World) -> None:
    client, th, uid = await trader(world)
    rid = _seed_rule(world, uid, outcome=None)
    r = await client.post(f"/v1/rules/{rid}/backtest", json={"version": 9}, headers=th)
    assert r.status_code == 404
    assert world.store.state.t.jobs == []


# --- run on paper (P3, S19) ----------------------------------------------------


def _passed_backtest(version_id: UUID) -> BacktestRow:
    return BacktestRow(
        uuid4(),
        version_id,
        {
            "total": _block("Dip", 34, 20, 600_000),
            "cases": [_block("c1", 34, 20, 600_000)],
            "source_tag": "price history",
        },
        {
            "outcome": "passed",
            "reasons": [],
            "robustness_lines": ["0 of 1,000 reshuffles x"],
            "computed_at": (NOW - timedelta(days=1)).isoformat(),
            "thresholds": {"stale_after_days": 35},
        },
        datetime(2023, 11, 4, tzinfo=UTC),
        datetime(2026, 11, 4, tzinfo=UTC),
        NOW,
        0,
        "lab-1.0.0",
    )


async def _runnable(world: World) -> tuple[Any, dict[str, str], UUID, UUID]:
    client, th, uid = await trader(world)
    seed_gold(world)
    rid = _seed_rule(world, uid)
    version_id = world.store.state.t.rules[rid][2][0].id
    world.store.state.t.backtests[version_id] = _passed_backtest(version_id)
    return client, th, rid, version_id


async def test_switch_on_defaults_for_his_own_rule_come_from_k1(world: World) -> None:
    client, _, rid, _ = await _runnable(world)
    d = (await client.get(f"/v1/rules/{rid}/switch-on")).json()
    assert d["rule_id"] == str(rid) and d["instrument"] == "Gold" and d["version"] == 2
    assert d["budget_paise"] == 1_000_000 and d["max_budget_paise"] == 2_500_000
    assert (d["per_trade_paise"], d["daily_loss_paise"]) == (20_000, 50_000)
    assert d["automatic_unlocked"] is True


async def test_switching_a_rule_on_creates_the_run_its_limits_and_a_mandate(world: World) -> None:
    client, th, rid, version_id = await _runnable(world)
    r = await client.post(
        f"/v1/rules/{rid}/switch-on", json={"budget_rupees": 10_000, "confirm": True}, headers=th
    )
    assert r.status_code == 200, r.text
    t = world.store.state.t
    assert len(t.runs) == len(t.limit_rows) == len(t.mandates) == 1
    assert t.runs[0]["strategy_version_id"] == version_id
    assert t.runs[0]["approval_mode"] == "confirm_each" and t.runs[0]["mode"] == "paper"
    assert t.runs[0]["catalogue_id"] is None
    actions = {a["action"] for a in world.store.state.audit}
    assert {"limits.signed", "mandate.signed", "rule.switched_on"} <= actions
    assert any(e["name"] == "rule_run_started" for e in world.store.state.events)
    assert r.json()["run_id"] == str(t.runs[0]["id"])


async def test_a_preview_of_a_rules_switch_on_creates_nothing(world: World) -> None:
    client, th, rid, _ = await _runnable(world)
    r = await client.post(f"/v1/rules/{rid}/switch-on", json={"budget_rupees": 5_000}, headers=th)
    assert r.status_code == 200 and r.json()["allowed"] is True
    assert world.store.state.t.runs == []


async def test_a_rule_that_did_not_pass_cannot_be_switched_on(world: World) -> None:
    client, th, uid = await trader(world)
    seed_gold(world)
    rid = _seed_rule(world, uid, outcome="did_not_pass")
    preview = await client.post(
        f"/v1/rules/{rid}/switch-on", json={"budget_rupees": 10_000}, headers=th
    )
    assert preview.json()["allowed"] is False
    assert preview.json()["block_reason"].startswith("Did not pass.")
    confirmed = await client.post(
        f"/v1/rules/{rid}/switch-on", json={"budget_rupees": 10_000, "confirm": True}, headers=th
    )
    assert confirmed.status_code == 409 and world.store.state.t.runs == []


async def test_a_rule_with_no_backtest_cannot_be_switched_on(world: World) -> None:
    client, th, uid = await trader(world)
    seed_gold(world)
    rid = _seed_rule(world, uid, outcome=None)
    r = await client.post(f"/v1/rules/{rid}/switch-on", json={"budget_rupees": 10_000}, headers=th)
    assert r.json()["allowed"] is False
    assert r.json()["block_reason"].startswith("Run the backtest")


async def test_his_own_rule_may_place_trades_for_him_too(world: World) -> None:
    client, th, rid, _ = await _runnable(world)
    r = await client.post(
        f"/v1/rules/{rid}/switch-on",
        json={"budget_rupees": 10_000, "approval": "automatic", "confirm": True},
        headers=th,
    )
    assert r.status_code == 200, r.text
    t = world.store.state.t
    assert t.runs[0]["approval_mode"] == t.mandates[0]["body"]["approval"] == "automatic"
    resumed = [
        await client.post(f"/v1/rules/{rid}/{verb}", headers=th) for verb in ("pause", "resume")
    ]
    assert "for you" in resumed[1].json()["message"]


async def test_a_limit_above_its_ceiling_is_refused_on_a_rule_too(world: World) -> None:
    client, th, rid, _ = await _runnable(world)
    r = await client.post(
        f"/v1/rules/{rid}/switch-on",
        json={"budget_rupees": 10_000, "per_trade_rupees": 201},
        headers=th,
    )
    assert r.json()["block_reason"] == "The most you can risk on one trade is 2% of the budget."


async def test_an_instrument_that_is_already_busy_blocks_the_rule(world: World) -> None:
    client, th, rid, _ = await _runnable(world)
    inst = world.store.state.t.instruments["XAUTUSD"]
    uid = next(u.id for u in world.store.state.users.values() if u.email == "ravi@example.com")
    world.store.state.t.owners[(uid, inst.id)] = "manual"
    r = await client.post(f"/v1/rules/{rid}/switch-on", json={"budget_rupees": 10_000}, headers=th)
    assert r.json()["block_reason"] == "Gold already has a trade open."


# --- turning one off and on again ---------------------------------------------


async def _switched_on(world: World) -> tuple[Any, dict[str, str], UUID]:
    client, th, rid, _ = await _runnable(world)
    on = await client.post(
        f"/v1/rules/{rid}/switch-on", json={"budget_rupees": 10_000, "confirm": True}, headers=th
    )
    assert on.status_code == 200, on.text
    return client, th, rid


async def test_a_running_rule_can_be_paused_and_started_again(world: World) -> None:
    client, th, rid = await _switched_on(world)
    paused = await client.post(f"/v1/rules/{rid}/pause", headers=th)
    assert paused.status_code == 200, paused.text
    assert paused.json()["status"] == "paused"
    assert "stop" in paused.json()["message"].lower()
    assert world.store.state.t.runs[0]["status"] == "paused"
    assert "rule.paused" in [a["action"] for a in world.store.state.audit]
    resumed = await client.post(f"/v1/rules/{rid}/resume", headers=th)
    assert resumed.status_code == 200 and resumed.json()["status"] == "running"
    assert world.store.state.t.runs[0]["status"] == "running"
    assert "rule.resumed" in [a["action"] for a in world.store.state.audit]


async def test_the_rule_screen_says_whether_its_run_is_running_or_paused(world: World) -> None:
    # S21 offers Pause or Resume, so it has to know which; `running` alone is
    # true for both (a paused run still owns the market).
    client, th, rid, _ = await _runnable(world)
    assert (await client.get(f"/v1/rules/{rid}", headers=th)).json()["run_status"] is None
    await client.post(
        f"/v1/rules/{rid}/switch-on", json={"budget_rupees": 10_000, "confirm": True}, headers=th
    )
    assert (await client.get(f"/v1/rules/{rid}", headers=th)).json()["run_status"] == "running"
    await client.post(f"/v1/rules/{rid}/pause", headers=th)
    assert (await client.get(f"/v1/rules/{rid}", headers=th)).json()["run_status"] == "paused"


async def test_pausing_a_rule_that_is_not_running_says_so(world: World) -> None:
    client, th, rid, _ = await _runnable(world)
    r = await client.post(f"/v1/rules/{rid}/pause", headers=th)
    assert r.status_code == 409 and "not running" in r.json()["error"]["message"].lower()


async def test_resuming_a_rule_that_is_already_running_says_so(world: World) -> None:
    client, th, rid = await _switched_on(world)
    assert (await client.post(f"/v1/rules/{rid}/resume", headers=th)).status_code == 409


# --- the refusals every new route shares --------------------------------------


async def test_signed_out_reaches_none_of_them(world: World) -> None:
    rid = uuid4()
    for path in ("/v1/rules", f"/v1/rules/{rid}/switch-on"):
        assert (await world.client.get(path)).status_code == 401
    for path in (
        "/v1/rules",
        f"/v1/rules/{rid}/versions",
        f"/v1/rules/{rid}/backtest",
        f"/v1/rules/{rid}/switch-on",
        f"/v1/rules/{rid}/pause",
        f"/v1/rules/{rid}/resume",
    ):
        assert (await world.client.post(path, json={})).status_code == 401


async def test_another_traders_rule_is_not_found_on_any_route(world: World) -> None:
    client, th, _ = await trader(world)
    world.ctx.rules = FakeRules(draft())  # type: ignore[assignment]
    rid = _seed_rule(world, uuid4())
    assert (await client.get(f"/v1/rules/{rid}/switch-on")).status_code == 404
    for path, body in (
        (f"/v1/rules/{rid}/versions", {"text": "x"}),
        (f"/v1/rules/{rid}/backtest", {}),
        (f"/v1/rules/{rid}/switch-on", {"budget_rupees": 10_000}),
        (f"/v1/rules/{rid}/pause", {}),
        (f"/v1/rules/{rid}/resume", {}),
    ):
        assert (await client.post(path, json=body, headers=th)).status_code == 404, path
