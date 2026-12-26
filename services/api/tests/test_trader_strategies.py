"""The marketplace (M1-M3), S17-S19: order, card, switch-on."""

from __future__ import annotations

from dataclasses import replace

from api_helpers import World
from trader_helpers import row, seed_gold, trader

from fortitude_worker.lab.card import MarketEntry, marketplace_order


async def test_the_list_arrives_in_the_servers_order_and_never_by_return(world: World) -> None:
    client, _, _ = await trader(world)
    t = world.store.state.t
    # Same robustness (100 of 1,000 lose). The smaller fall comes first, whatever it earned.
    t.catalogue += [
        row("big-fall", "Alpha", deepest=900_000, net=9_000_000),
        row("small-fall", "Zulu", deepest=100_000, net=10_000),
        row("steadier", "Mike", losses=10, deepest=500_000, net=1),
        row("no-figures", "Nope", with_summary=False),
    ]
    reply = await client.get("/v1/strategies")
    assert reply.status_code == 200, reply.text
    body = reply.json()
    assert [s["slug"] for s in body["strategies"]] == ["steadier", "small-fall", "big-fall"]
    assert [s["robustness_bps"] for s in body["strategies"]] == [9900, 9000, 9000]
    # Fewer than two Listed is not the case here; three are.
    assert "note" not in body


async def test_the_order_is_the_labs_own_order(world: World) -> None:
    client, _, _ = await trader(world)
    t = world.store.state.t
    rows = [
        row("a", "Beta", losses=50, deepest=3),
        row("b", "alpha", losses=50, deepest=3),
        row("c", "Gamma", losses=5, deepest=9),
        row("d", "Delt", losses=200, deepest=1),
    ]
    t.catalogue += rows
    got = [s["name"] for s in (await client.get("/v1/strategies")).json()["strategies"]]
    entries = [
        MarketEntry(r.name, 1000, losses, d)
        for r, losses, d in zip(rows, (50, 50, 5, 200), (3, 3, 9, 1), strict=True)
    ]
    assert got == [e.name for e in marketplace_order(entries)]


async def test_a_gate_that_has_not_run_never_outranks_one_that_has(world: World) -> None:
    client, _, _ = await trader(world)
    t = world.store.state.t
    unrun = row("unrun", "Aaa", status="paper", gate_status="not_run")
    unrun = replace(unrun, gate_result=None)
    t.catalogue += [unrun, row("ok", "Zzz", losses=190)]
    names = [s["slug"] for s in (await client.get("/v1/strategies")).json()["strategies"]]
    assert names == ["ok", "unrun"]


async def test_few_listed_shows_the_note(world: World) -> None:
    client, _, _ = await trader(world)
    world.store.state.t.catalogue.append(row("one", "One"))
    assert "note" in (await client.get("/v1/strategies")).json()


async def test_the_card_has_every_section_and_pre_scaled_curve(world: World) -> None:
    client, _, _ = await trader(world)
    seed_gold(world)
    world.store.state.t.catalogue.append(row("gold", "Gold trend-follower"))
    card = (await client.get("/v1/strategies/gold")).json()
    assert card["rules"][0]["kind"] == "when" and card["rules"][-1]["kind"] == "stop"
    assert card["replicates"]["url"].startswith("https://")
    assert (card["worst_month_paise"], card["deepest_fall_paise"], card["return_paise"]) == (
        -150_000,
        340_000,
        1_250_000,
    )
    pts = card["curve"]["points"]
    assert pts[0]["x"] == 0 and pts[-1]["x"] == 1000
    assert min(p["y"] for p in pts) == 0 and max(p["y"] for p in pts) == 1000
    assert all(isinstance(p["x"], int) and isinstance(p["y"], int) for p in pts)
    a, b = card["curve"]["deepest_fall_from"], card["curve"]["deepest_fall_to"]
    assert (a, b) == (2, 3)
    assert card["curve"]["caption"].startswith("Deepest fall: ₹3,400")
    assert card["can_switch_on"] is True
    assert card["robustness_lines"] == [
        "0 of 1,000 reshuffles of the trade order ran into the 15% loss limit",
        "100 of 1,000 resamples of the trades ended in a loss",
    ]
    text = str(card).lower()
    for banned in ("delta", "binance", "recommended", "guaranteed"):
        assert banned not in text


async def test_a_failed_gate_shows_its_reasons_and_no_switch_on(world: World) -> None:
    client, _, _ = await trader(world)
    seed_gold(world)
    world.store.state.t.catalogue.append(
        row("bad", "Bad", status="paper", gate_status="did_not_pass")
    )
    card = (await client.get("/v1/strategies/bad")).json()
    assert card["can_switch_on"] is False
    assert card["robustness_lines"][0] == "Did not pass the safety check"
    assert "Not positive" in card["robustness_lines"][1]
    assert card["paper_note"]


async def test_too_few_trades_hides_switch_on(world: World) -> None:
    client, _, _ = await trader(world)
    seed_gold(world)
    world.store.state.t.catalogue.append(row("thin", "Thin", trades=12))
    card = (await client.get("/v1/strategies/thin")).json()
    assert card["can_switch_on"] is False
    assert card["switch_on_reason"] == "Too few trades to judge."


async def test_an_unknown_or_unfigured_strategy_is_not_found(world: World) -> None:
    client, _, _ = await trader(world)
    world.store.state.t.catalogue.append(row("empty", "Empty", with_summary=False))
    assert (await client.get("/v1/strategies/empty")).status_code == 404
    assert (await client.get("/v1/strategies/nothing")).status_code == 404


# --- switch-on ---------------------------------------------------------------


async def _ready(world: World) -> tuple[object, dict[str, str]]:
    client, th, _ = await trader(world)
    seed_gold(world)
    world.store.state.t.catalogue.append(row("gold", "Gold trend-follower"))
    return client, th


async def test_defaults_come_from_k1_and_the_ladder_is_locked(world: World) -> None:
    client, _ = await _ready(world)
    d = (await client.get("/v1/strategies/gold/switch-on")).json()  # type: ignore[attr-defined]
    assert d["budget_paise"] == 1_000_000 and d["max_budget_paise"] == 2_500_000
    assert (d["per_trade_paise"], d["daily_loss_paise"], d["total_loss_paise"]) == (
        20_000,
        50_000,
        150_000,
    )
    assert d["worst_day_paise"] == 50_000
    assert d["automatic_unlocked"] is True and "stop" in d["automatic_note"]


async def test_a_preview_recomputes_and_creates_nothing(world: World) -> None:
    client, th = await _ready(world)
    r = await client.post(  # type: ignore[attr-defined]
        "/v1/strategies/gold/switch-on",
        json={"budget_rupees": 5000, "per_trade_rupees": 80},
        headers=th,
    )
    b = r.json()
    assert r.status_code == 200 and b["allowed"] is True
    assert (b["budget_paise"], b["per_trade_paise"], b["per_trade_cap_paise"]) == (
        500_000,
        8_000,
        10_000,
    )
    assert b["worst_day_paise"] == 25_000
    assert world.store.state.t.runs == []


async def test_a_limit_above_its_ceiling_is_refused(world: World) -> None:
    client, th = await _ready(world)
    r = await client.post(  # type: ignore[attr-defined]
        "/v1/strategies/gold/switch-on",
        json={"budget_rupees": 10_000, "per_trade_rupees": 201},
        headers=th,
    )
    assert r.json()["allowed"] is False
    assert r.json()["block_reason"] == "The most you can risk on one trade is 2% of the budget."
    r = await client.post(  # type: ignore[attr-defined]
        "/v1/strategies/gold/switch-on",
        json={"budget_rupees": 10_000, "daily_loss_rupees": 501, "confirm": True},
        headers=th,
    )
    assert r.status_code == 409 and world.store.state.t.runs == []


async def test_his_choice_is_what_he_signs(world: World) -> None:
    client, th = await _ready(world)
    r = await client.post(  # type: ignore[attr-defined]
        "/v1/strategies/gold/switch-on",
        json={"budget_rupees": 10_000, "approval": "automatic", "confirm": True},
        headers=th,
    )
    assert r.status_code == 200, r.text
    assert r.json()["approval"] == "automatic" and "for you" in r.json()["message"]
    t = world.store.state.t
    assert t.runs[0]["approval_mode"] == "automatic"
    assert t.mandates[0]["body"]["approval"] == "automatic"
    signed = next(a for a in world.store.state.audit if a["action"] == "mandate.signed")
    assert signed["inputs"]["approval"] == "automatic"


async def test_nothing_can_be_switched_on_while_the_trading_part_is_off(world: World) -> None:
    client, th = await _ready(world)
    world.ctx.config.settings.strategy_runs_enabled = False
    card = (await client.get("/v1/strategies/gold")).json()  # type: ignore[attr-defined]
    assert card["can_switch_on"] is False and card["switch_on_reason"].startswith("This cannot be")
    r = await client.post(  # type: ignore[attr-defined]
        "/v1/strategies/gold/switch-on", json={"budget_rupees": 10_000, "confirm": True}, headers=th
    )
    assert r.status_code == 409 and world.store.state.t.runs == []


async def test_a_strategy_that_buys_after_the_us_close_cannot_be_switched_on(world: World) -> None:
    client, th = await _ready(world)
    gold = world.store.state.t.catalogue[-1]
    world.store.state.t.catalogue[-1] = replace(
        gold, spec={**gold.spec, "instrument": "APPLE", "timeframe": "1d"}
    )
    r = await client.post(  # type: ignore[attr-defined]
        "/v1/strategies/gold/switch-on", json={"budget_rupees": 10_000}, headers=th
    )
    assert r.json()["allowed"] is False and "can never trade" in r.json()["block_reason"]


async def test_a_run_is_paused_started_again_and_switched_off(world: World) -> None:
    client, th = await _ready(world)
    on = await client.post(  # type: ignore[attr-defined]
        "/v1/strategies/gold/switch-on", json={"budget_rupees": 10_000, "confirm": True}, headers=th
    )
    run = on.json()["run_id"]

    async def tap(verb: str) -> tuple[int, str]:
        r = await client.post(f"/v1/runs/{run}/{verb}", headers=th)  # type: ignore[attr-defined]
        return r.status_code, t_status()

    def t_status() -> str:
        return str(world.store.state.t.runs[0]["status"])

    assert await tap("resume") == (409, "running")
    assert await tap("pause") == (200, "paused")
    uid = world.store.state.t.runs[0]["user_id"]
    world.store.state.t.user_kill.add(uid)
    assert await tap("resume") == (409, "paused")
    assert await tap("switch-off") == (200, "stopped")  # stricter, so STOP does not matter
    assert await tap("pause") == (404, "stopped")
    actions = [a["action"] for a in world.store.state.audit]
    assert {"strategy.paused", "strategy.switched_off"} <= set(actions)


async def test_signing_creates_one_run_one_limits_row_one_mandate_and_the_audit(
    world: World,
) -> None:
    client, th = await _ready(world)
    r = await client.post(  # type: ignore[attr-defined]
        "/v1/strategies/gold/switch-on",
        json={"budget_rupees": 10_000, "version": 1, "confirm": True},
        headers=th,
    )
    assert r.status_code == 200, r.text
    t = world.store.state.t
    assert len(t.runs) == len(t.limit_rows) == len(t.mandates) == 1
    assert t.runs[0]["approval_mode"] == "confirm_each" and t.runs[0]["mode"] == "paper"
    assert t.mandates[0]["signed_via"] == "app_tap"
    actions = [a["action"] for a in world.store.state.audit]
    assert {"limits.signed", "mandate.signed", "strategy.switched_on"} <= set(actions)
    assert any(e["name"] == "strategy_switched_on" for e in world.store.state.events)
    # A second run on the same instrument is blocked.
    again = await client.post(  # type: ignore[attr-defined]
        "/v1/strategies/gold/switch-on", json={"budget_rupees": 10_000, "confirm": True}, headers=th
    )
    assert again.status_code == 409 and len(t.runs) == 1


async def test_a_stale_version_is_refused_and_a_manual_trade_blocks(world: World) -> None:
    client, th = await _ready(world)
    stale = await client.post(  # type: ignore[attr-defined]
        "/v1/strategies/gold/switch-on",
        json={"budget_rupees": 10_000, "version": 0 + 7, "confirm": True},
        headers=th,
    )
    assert stale.status_code == 409
    inst = world.store.state.t.instruments["XAUTUSD"]
    uid = next(u.id for u in world.store.state.users.values() if u.email == "ravi@example.com")
    world.store.state.t.owners[(uid, inst.id)] = "manual"
    blocked = await client.post(  # type: ignore[attr-defined]
        "/v1/strategies/gold/switch-on", json={"budget_rupees": 10_000}, headers=th
    )
    assert blocked.json()["block_reason"] == "Gold already has a trade open."
    # The card says the same thing, and says "running" when it is a run that has the market.
    card = (await client.get("/v1/strategies/gold")).json()  # type: ignore[attr-defined]
    assert card["switch_on_reason"] == "Gold already has a trade open."
    world.store.state.t.owners.clear()
    on = {"budget_rupees": 10_000, "confirm": True}
    await client.post("/v1/strategies/gold/switch-on", json=on, headers=th)  # type: ignore[attr-defined]
    card = (await client.get("/v1/strategies/gold")).json()  # type: ignore[attr-defined]
    assert card["switch_on_reason"] == "You already have a strategy running on Gold."


async def test_a_paused_platform_and_a_big_budget_block(world: World) -> None:
    client, th = await _ready(world)
    big = await client.post(  # type: ignore[attr-defined]
        "/v1/strategies/gold/switch-on", json={"budget_rupees": 90_000}, headers=th
    )
    assert big.json()["block_reason"] == "The budget is more than your free balance."
    from fortitude_api.store_reporting import KillState

    world.store.state.r.kill = KillState(engaged=True)
    paused = await client.post(  # type: ignore[attr-defined]
        "/v1/strategies/gold/switch-on", json={"budget_rupees": 10_000}, headers=th
    )
    assert paused.json()["block_reason"].startswith("Trading is paused")


async def test_signed_out_reads_nothing(world: World) -> None:
    for path in ("/v1/strategies", "/v1/strategies/x", "/v1/strategies/x/switch-on"):
        assert (await world.client.get(path)).status_code == 401


async def test_an_hourly_strategys_card_calls_its_average_hourly(world: World) -> None:
    """The card used to say "day" whatever the rule actually read.

    `_rule_lines` called `case_lines(case)` and took the "1d" default, while
    every other caller passes `spec["timeframe"]`. All three launch strategies
    are daily, so the output was right by coincidence; an hourly one would have
    told the trader its rule watched a 100-day average when it watches 100
    hourly bars. The words on the card have to be the rule that runs.
    """
    client, _, _ = await trader(world)
    seed_gold(world)
    hourly = row("gold-hourly", "Gold trend-follower")
    hourly.spec["timeframe"] = "1h"
    world.store.state.t.catalogue.append(hourly)
    world.store.state.t.catalogue.append(row("gold", "Gold trend-follower"))

    when = next(
        r["text"]
        for r in (await client.get("/v1/strategies/gold-hourly")).json()["rules"]
        if r["kind"] == "when"
    )
    assert "100-hour average" in when and "day" not in when

    # The daily one is unchanged, so this is the timeframe being read, not
    # "hour" replacing "day" everywhere.
    daily = next(
        r["text"]
        for r in (await client.get("/v1/strategies/gold")).json()["rules"]
        if r["kind"] == "when"
    )
    assert "100-day average" in daily


async def test_figures_built_on_backup_history_say_so_on_the_list_and_the_card(
    world: World,
) -> None:
    """ADR 0009: the desk's own sentence reaches the trader, and no third party is named."""
    client, _, _ = await trader(world)
    seed_gold(world)
    note = (
        "Backtested on 6 years of history from a backup source "
        "(this instrument's own prices from Mar 2026)"
    )
    backed = row("gold", "Gold trend-follower", status="paper")
    backed.backtest_summary.update(
        data_source="backup", warnings=[note], history={"years": 6, "backup_bars": 2036}
    )
    world.store.state.t.catalogue += [backed, row("plain", "Plain")]

    listed = {s["slug"]: s for s in (await client.get("/v1/strategies")).json()["strategies"]}
    assert listed["gold"]["history_note"] == note
    assert "history_note" not in listed["plain"]

    card = (await client.get("/v1/strategies/gold")).json()
    assert f"{note}." in card["notes"]
    assert card["stamp"].endswith("source: price history and a backup source")
    plain = (await client.get("/v1/strategies/plain")).json()
    assert plain["stamp"].endswith("source: price history")
    assert not any(n.startswith("Backtested on") for n in plain["notes"])
    text = str(card).lower()
    for banned in ("delta", "binance", "paxg"):
        assert banned not in text


async def test_a_beta_listing_says_it_is_not_quality_checked_everywhere(world: World) -> None:
    """ADR 0011: listed on its backtest alone, flagged on the list, the card and the button."""
    client, _, _ = await trader(world)
    seed_gold(world)
    beta = replace(row("beta", "Beta", gate_status="did_not_pass", trades=12), beta_unchecked=True)
    world.store.state.t.catalogue.append(beta)
    (item,) = (await client.get("/v1/strategies")).json()["strategies"]
    assert item["quality_checked"] is False
    assert item["status_label"] == "Listed · Backtested only, not yet quality-checked"
    card = (await client.get("/v1/strategies/beta")).json()
    assert card["quality_checked"] is False
    assert card["notes"][0].startswith("Backtested only, not yet quality-checked")
    assert "Only 12 trades; too few to judge" in card["notes"]
    # The gate's real verdict is still shown, and he may switch it on.
    assert card["robustness_lines"][0] == "Did not pass the safety check"
    assert card["can_switch_on"] is True


async def test_without_the_flag_nothing_about_a_listing_changes(world: World) -> None:
    client, _, _ = await trader(world)
    seed_gold(world)
    world.store.state.t.catalogue.append(row("gold", "Gold trend-follower"))
    (item,) = (await client.get("/v1/strategies")).json()["strategies"]
    assert item["quality_checked"] is True and item["status_label"] == "Listed"
    card = (await client.get("/v1/strategies/gold")).json()
    assert card["quality_checked"] is True
    assert not any("quality-checked" in n for n in card["notes"])
