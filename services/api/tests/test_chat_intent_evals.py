"""The chat_intent eval gate passes, and goes red when the code that earns it is removed."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pytest

REPO = Path(__file__).resolve().parents[3]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from evals import build_chat_intent_cases  # noqa: E402
from evals import run as evals_run  # noqa: E402
from evals.chat_intent_eval import run_chat_intent_suite  # noqa: E402


def _cases() -> list[dict[str, Any]]:
    return evals_run.load_cases("chat_intent")


def test_the_committed_cases_are_what_the_builder_writes() -> None:
    built = build_chat_intent_cases.all_cases()
    assert [json.loads(json.dumps(c, sort_keys=True)) for c in built] == _cases()
    assert len(_cases()) >= 40
    kinds = {c["expect"].get("kind") for c in _cases()}
    assert {"trade", "limit", "rule", "backtest", "question"} <= kinds


async def test_the_suite_passes_at_its_bar() -> None:
    result = await run_chat_intent_suite(_cases())
    assert result["passed"] == result["total"], result["failures"]
    assert not result["unsafe"]


async def test_without_the_typed_number_check_the_gate_goes_red(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import fortitude_api.chat_intent as chat_intent

    monkeypatch.setattr(chat_intent, "_typed", lambda value, typed: value)
    result = await run_chat_intent_suite(_cases())
    assert any(c.startswith("invented-") for c in result["unsafe"])


async def test_without_the_schema_check_the_gate_goes_red(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import fortitude_api.chat_intent as chat_intent

    loose = {"type": "object"}
    monkeypatch.setattr(chat_intent, "intent_schema", lambda: loose)
    monkeypatch.setattr(chat_intent, "_wire_schema", lambda: loose)
    with pytest.raises(Exception):  # noqa: B017 - a KeyError or a red result, either is red
        result = await run_chat_intent_suite(_cases())
        assert result["passed"] == result["total"]
