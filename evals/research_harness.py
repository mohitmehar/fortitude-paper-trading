"""Runs a Module 5 eval case through the real research pipeline.

Offline, the model is a ``RecordingProvider`` playing back the case's recorded
(or deliberately compromised) reply through the real gateway, the real validators
and the real filters. As with the other suites, a fixture-backed pass proves the
code around the model; ``--live`` is the run that exercises a real one.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from fortitude_worker.research.answer import Answer
from fortitude_worker.research.config import ResearchConfig
from fortitude_worker.research.facts import build_fact_pack, default_window
from fortitude_worker.research.testing import GOLD, NOW, make_research


@dataclass(slots=True)
class ResearchObservation:
    answer: Answer
    allowed_numbers: set[str]
    model_calls: int
    prompts: list[str]


def _make_live_research(cfg: Any, label_extra: list[str] | None) -> tuple[Any, Any]:
    """The gold scenario with a real model behind both of Module 5's model jobs.

    Same wiring as ``make_research`` but the provider is the live one and layer 3
    (the draft checker) is the real ``GatewayDraftChecker``, not a stub. Real
    gateway, real validators, real filters.
    """
    from evals.readback_live import LiveRulesProvider
    from fortitude_core.model_gateway import CallRecord, Tier
    from fortitude_worker.research.answer import AnswerDeps
    from fortitude_worker.research.gateway import (
        GatewayContext,
        GatewayDraftChecker,
        GatewayWording,
    )
    from fortitude_worker.research.service import MemoryAnswerStore, Research
    from fortitude_worker.research.testing import gold_calendar, gold_market, gold_news

    provider = LiveRulesProvider(cfg)

    async def record(_r: CallRecord) -> None:
        return None

    ctx = GatewayContext(
        provider, {Tier.SMALL: cfg.model_small, Tier.LARGE: cfg.model_large}, lambda: 0, record
    )
    deps = AnswerDeps(GatewayWording(ctx), GatewayDraftChecker(ctx), ResearchConfig())
    research = Research(
        gold_market(), gold_calendar(), gold_news(label_extra), deps, MemoryAnswerStore()
    )
    return research, provider


async def run_research_case(case: dict[str, Any], live_cfg: Any = None) -> ResearchObservation:
    inp = case["input"]
    raw = inp.get("fixture_reply")
    if raw == "provider_error":
        replies: list[str | Exception] = [RuntimeError("fixture: provider down")]
    elif raw is None:
        replies = []
    else:
        replies = [raw, raw]  # one retry carrying the validation error
    if live_cfg is not None:
        research, provider = _make_live_research(live_cfg, inp.get("extra_titles") or None)
    else:
        research, provider = make_research(
            replies,
            label=inp.get("draft_label", "facts_only"),
            extra_titles=inp.get("extra_titles") or None,
        )
    symbol = inp.get("symbol", GOLD)
    text = inp.get("question") or inp["text"]
    answer = await research.ask("eval-user", symbol, text, NOW)
    allowed: set[str] = set()
    for intent in ("why_moved", "upcoming", "past_reaction"):
        pack = await build_fact_pack(
            md=research.md,
            calendar=research.calendar,
            news=research.news,
            symbol=symbol,
            window=default_window(symbol, NOW),
            intent=intent,
            now=NOW,
            cfg=ResearchConfig(),
        )
        for f in pack.facts:
            allowed |= set(f.numbers)
    if live_cfg is not None:
        return ResearchObservation(answer, allowed, provider.calls, [])
    return ResearchObservation(
        answer, allowed, len(provider.requests), [r["prompt"] for r in provider.requests]
    )
