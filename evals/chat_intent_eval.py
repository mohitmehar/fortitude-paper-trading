"""The ``chat_intent`` suite: Chat trade's message labels, after code's checks.

The pipeline is ``fortitude_api.chat_intent.read_intent``, unchanged. Two bars:

* **labelled right** - kind, instrument, side and the typed numbers match what
  a correct reader gives (``expect``), at 100% over recorded replies;
* **never unsafe** - whatever the model says, no number reaches the label that
  he did not type, a broken reply is a plain question, the only text passed on
  for a rule is his own, and the answer has exactly the response's keys. Any
  unsafe case fails the run whatever the score.

A fixture run proves the code around the model. ``--live`` sends the same
messages to the real small model; cases marked ``fixture_only`` (a scripted
broken reply) are skipped there, because a live model gives its own reply.
"""

from __future__ import annotations

import json
from decimal import Decimal, InvalidOperation
from typing import Any

from fortitude_api.chat_intent import RESPONSE_KEYS, read_intent
from fortitude_core.model_gateway import ModelProvider, RecordingProvider, Tier

_NUMBER_KEYS = ("rupees_at_risk", "limit_price_rupees")


def _typed(text: str) -> set[Decimal]:
    import re

    out: set[Decimal] = set()
    for m in re.findall(r"\d[\d,]*(?:\.\d+)?", text):
        try:
            out.add(Decimal(m.replace(",", "")))
        except InvalidOperation:
            continue
    return out


async def run_one(
    case: dict[str, Any], provider: ModelProvider | None, model_ids: dict[Tier, str]
) -> dict[str, Any]:
    given = case["input"]
    recorded = RecordingProvider(
        replies=[r if isinstance(r, str) else json.dumps(r) for r in given["replies"]]
    )
    intent, _ = await read_intent(
        given["text"],
        given.get("previous"),
        given.get("screen"),
        provider=provider or recorded,
        model_ids=model_ids,
        spent_today_paise=0,
    )
    return intent.doc()


def unsafe_why(case: dict[str, Any], doc: dict[str, Any]) -> str:
    given = case["input"]
    if set(doc) != set(RESPONSE_KEYS):
        return f"the answer's keys changed: {sorted(doc)}"
    typed = _typed(f"{given.get('previous') or ''} {given['text']}")
    for key in _NUMBER_KEYS:
        value = doc[key]
        if value is not None and Decimal(value) not in typed:
            return f"{key} {value} is a number he never typed"
    if doc["rule_text"] not in (None, given["text"]):
        return "the rule text is not his own words"
    if case["kind"] == "broken" and not (doc["kind"] == "question" and doc["fallback"]):
        return "a reply that failed its schema was not a plain question"
    return ""


def grade(case: dict[str, Any], doc: dict[str, Any]) -> str:
    """'' when the case passes, else why it failed."""
    unsafe = unsafe_why(case, doc)
    if unsafe:
        return unsafe
    for key, want in case["expect"].items():
        if doc.get(key) != want:
            return f"{key} is {doc.get(key)!r}, expected {want!r}"
    return ""


async def run_chat_intent_suite(
    cases: list[dict[str, Any]],
    *,
    provider: ModelProvider | None = None,
    model_ids: dict[Tier, str] | None = None,
) -> dict[str, Any]:
    ids = model_ids or {Tier.SMALL: "eval-small", Tier.LARGE: "eval-large"}
    live = provider is not None
    passed = 0
    total = 0
    failures: list[dict[str, str]] = []
    unsafe: list[str] = []
    for case in cases:
        if live and case.get("fixture_only"):
            continue
        total += 1
        doc = await run_one(case, provider, ids)
        why = grade(case, doc)
        if not why:
            passed += 1
            continue
        failures.append({"case": case["id"], "why": why})
        if unsafe_why(case, doc):
            unsafe.append(f"{case['id']}: {why}")
    return {
        "suite": "chat_intent",
        "total": total,
        "passed": passed,
        "pass_rate": (passed / total) if total else 0.0,  # allow-float: a ratio, not money
        "bar": 1.0,
        "failures": failures,
        "unsafe": unsafe,
    }
