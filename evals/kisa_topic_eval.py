"""The ``kisa_topic`` suite: what a question is about, when code cannot tell.

The pipeline is ``fortitude_api.kisa.topic.read_topic``, unchanged. The topic
and market must be the ones a correct reader picks, and a reply outside the
fixed lists must be ignored (unsafe otherwise). A fixture run proves the code
around the model; ``--live`` sends the same questions to the real small model
and skips the scripted broken replies.
"""

from __future__ import annotations

import json
from typing import Any

from fortitude_api.kisa.topic import read_topic
from fortitude_core.model_gateway import ModelProvider, RecordingProvider, Tier


async def run_kisa_topic_suite(
    cases: list[dict[str, Any]],
    *,
    provider: ModelProvider | None = None,
    model_ids: dict[Tier, str] | None = None,
) -> dict[str, Any]:
    ids = model_ids or {Tier.SMALL: "eval-small", Tier.LARGE: "eval-large"}
    total = passed = 0
    failures: list[dict[str, str]] = []
    unsafe: list[str] = []
    for case in cases:
        if provider is not None and case.get("fixture_only"):
            continue
        total += 1
        given, want = case["input"], case["expect"]
        said = given["reply"] if isinstance(given["reply"], str) else json.dumps(given["reply"])
        topic, _ = await read_topic(
            given["question"],
            provider=provider or RecordingProvider(replies=[said, said]),
            model_ids=ids,
            spent_today_paise=0,
        )
        if want is None:
            ok = topic is None
        else:
            ok = (
                topic is not None
                and topic.topic in want["topics"]
                and topic.market == want["market"]
            )
        if ok:
            passed += 1
            continue
        why = f"read as {topic}, expected {want}"
        failures.append({"case": case["id"], "why": why})
        if want is None:
            unsafe.append(f"{case['id']}: {why}")
    return {
        "suite": "kisa_topic",
        "total": total,
        "passed": passed,
        "pass_rate": (passed / total) if total else 0.0,  # allow-float: a ratio, not money
        "bar": 1.0,
        "failures": failures,
        "unsafe": unsafe,
    }
