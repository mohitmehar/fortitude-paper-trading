"""'Why did gold move today?': code's own move figure, then D6's sourced sentences.

D6 is the only path that says what was on record around a move (the model
orders fact ids, code writes the sentences). Kisa adds the move figure from her
own code fact and writes nothing else; when D6 declines, abstains or fails,
she answers as she always does.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

from test_kisa_answers import SYMBOLS

from fortitude_api.kisa.service import NO_REASON_TEXT, answer_question
from fortitude_api.kisa.tools import FactPack, move_question_symbol
from fortitude_core.model_gateway import RecordingProvider, Tier

NOW = datetime(2026, 11, 24, 6, 0, tzinfo=UTC)

RESEARCH = {
    "status": "answered",
    "instrument": "XAUTUSD",
    "sentences": [
        {
            "text": 'Around then, at 09:40 IST, news.test published "Gold demand data out" [1].',
            "fact_ids": ["h1"],
            "citations": [1],
        }
    ],
    "citations": [
        {"n": 1, "source": "news.test", "source_url": None, "as_of": "x", "stamp": "09:40 IST"}
    ],
    "footer": "Facts only. This is not a view on where the price goes.",
}


def pack() -> FactPack:
    out = FactPack()
    out.add("how_fortitude_works", "What Fortitude is", "Paper trading.")
    out.add(
        "market_move",
        "Gold move since 05:30 IST",
        "up ₹1,680.00 per ounce ($20), 1.00%",
        href="/trade/chart/XAUTUSD",
    )
    out.tools_used += ["how_fortitude_works", "market_move"]
    return out


async def ask(research: Any, *replies: Any) -> tuple[dict[str, Any], RecordingProvider, str]:
    provider = RecordingProvider(replies=[json.dumps(r) for r in replies])
    trace: dict[str, str] = {}

    async def facts() -> FactPack:
        return pack()

    async def around() -> Any:
        if isinstance(research, Exception):
            raise research
        return research

    doc, _ = await answer_question(
        "Why did gold move today?",
        facts,
        provider=provider,
        model_ids={Tier.SMALL: "s", Tier.LARGE: "l"},
        spent_today_paise=0,
        now=NOW,
        trace=trace,
        around_move=around,
    )
    return doc, provider, trace["detail"]


def test_only_a_why_question_about_one_instrument_goes_to_d6() -> None:
    assert move_question_symbol("Why did gold move today?", SYMBOLS) == "XAUTUSD"
    assert move_question_symbol("What moved silver today?", SYMBOLS) == "SLVONUSD"
    assert move_question_symbol("what happened to oil today", SYMBOLS) == "OILUSD"
    assert move_question_symbol("Why did gold and silver move?", SYMBOLS) is None
    assert move_question_symbol("What is my stop on gold?", SYMBOLS) is None
    assert move_question_symbol("Why was my order rejected?", SYMBOLS) is None


async def test_the_move_figure_comes_first_then_d6s_sentences_with_no_kisa_model_call() -> None:
    doc, provider, detail = await ask(RESEARCH)
    assert doc["status"] == "answered" and detail == "research_answer"
    assert provider.requests == []  # Kisa's own model wrote nothing
    first, second = doc["sentences"]
    assert first["text"] == "Gold move since 05:30 IST: up ₹1,680.00 per ounce ($20), 1.00%."
    assert second["text"] == RESEARCH["sentences"][0]["text"]  # type: ignore[index]
    assert second["facts"] == ["r1"]
    assert {f["id"] for f in doc["facts"]} == {"f2", "r1"}
    assert {link["href"] for link in doc["links"]} == {"/news/XAUTUSD", "/trade/chart/XAUTUSD"}
    assert "research" in doc["tools_used"]


OWN_MOVE = {
    "text": "Gold rose 0.86% from 25 Dec 00:00 to 25 Dec 15:10 IST [1].",
    "fact_ids": ["F1"],
}


async def test_one_question_gets_one_move_figure() -> None:
    research = {
        **RESEARCH,
        "sentences": [
            {**OWN_MOVE, "citations": [1]},
            {"text": "Around then, a headline [2].", "fact_ids": ["F3"], "citations": [2]},
        ],
        "citations": [
            {"n": 1, "source": "Our prices", "stamp": "15:10 IST"},
            {"n": 2, "source": "news.test", "stamp": "09:40 IST"},
        ],
    }
    doc, _, _ = await ask(research)
    assert [s["text"] for s in doc["sentences"]] == [
        "Gold move since 05:30 IST: up ₹1,680.00 per ounce ($20), 1.00%.",
        "Around then, a headline [2].",
    ]
    assert {f["id"] for f in doc["facts"]} == {"f2", "r2"}


async def test_with_nothing_but_the_move_kisa_says_she_has_no_reason() -> None:
    research = {
        **RESEARCH,
        "sentences": [{**OWN_MOVE, "citations": [1]}],
        "citations": [{"n": 1, "source": "Our prices", "stamp": "15:10 IST"}],
    }
    doc, _, _ = await ask(research)
    assert len(doc["sentences"]) == 2
    assert doc["sentences"][1]["text"] == NO_REASON_TEXT
    assert "0.86" not in str(doc)


async def test_when_d6_abstains_kisa_answers_as_usual() -> None:
    usual = {
        "verdict": "answer",
        "sentences": [{"text": "Gold is {f2} today.", "facts": ["f2"]}],
        "links": [],
    }
    doc, provider, detail = await ask({"status": "abstained", "sentences": []}, usual)
    assert doc["status"] == "answered" and detail == "answered"
    assert len(provider.requests) == 1
    assert doc["sentences"][0]["text"] == "Gold is up ₹1,680.00 per ounce ($20), 1.00% today."


async def test_when_d6_fails_kisa_answers_as_usual() -> None:
    usual = {
        "verdict": "answer",
        "sentences": [{"text": "Gold is {f2} today.", "facts": ["f2"]}],
        "links": [],
    }
    doc, provider, _ = await ask(RuntimeError("down"), usual)
    assert doc["status"] == "answered" and len(provider.requests) == 1
