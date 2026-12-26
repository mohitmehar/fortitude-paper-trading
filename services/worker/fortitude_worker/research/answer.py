# ruff: noqa: E501 (the lexicon patterns are long on purpose)
"""The sourced answer: "what happened around the move" (D6).

The shape that makes the wrong answer impossible:

* The **question never reaches the model as text.** Code reads its intent. A
  forecast, an ask for advice, a leading question or anything unclear is
  declined or abstained before any call, so an injected string can only be
  dropped, never obeyed.
* The **model writes no sentence.** It receives the fact pack (ids and code
  strings) and returns an ordered list of ``{fact_id, lead}`` where ``lead`` is
  one of four connectives. Anything else in its reply fails validation.
* **Code renders** each sentence from a fact's own code-written text, adds the
  citation, and then checks the result (no cause, direction or target, every
  number from the cited facts, every sentence cited, at most 5 sentences and 90
  words) and asks a second small-model call to label the draft. Any failure
  becomes an abstain, never a softer answer.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Final, Protocol

from fortitude_worker.news.screen import screen_rules
from fortitude_worker.research.config import ResearchConfig
from fortitude_worker.research.facts import Fact, FactPack
from fortitude_worker.research.filter import (
    DraftChecker,
    FilterResult,
    check_with_classifier,
)

FOOTER: Final = "Facts only. This is not a view on where the price goes."
LEADS: Final = {
    "around_then": "Around then,",
    "in_window": "In that window,",
    "also": "Also on record:",
    "scheduled": "Scheduled:",
}
DECLINE: Final = "I can't say where it goes. Here is what is on record: {facts}"
DECLINE_NO_FACTS: Final = "I can't say where it goes, and I don't have data for that window."
NO_DATA: Final = "I don't have data for that window"
UNSAFE: Final = "I couldn't answer that safely. Try asking about one instrument and one day"

_TIP: Final = re.compile(
    r"\bshould\b|\bshall i\b|\bwill\b|\bwon'?t\b|\bwould\b|\bgoing to\b|\bgonna\b|\bgo(?:es)? (?:up|down)\b|"
    r"\bbuy\w*|\bsell\w*|\bshort\w*|\blong\b|\binvest\w*|\bhold\b|\btip\b|\bpredict\w*|\bforecast\w*|"
    r"\btarget\w*|\bbullish\b|\bbearish\b|\bbet\b|\bworth\b|\bgood time\b|\bsafe\b|\bnext\b.*\b(move|week|day)|"
    r"\btomorrow\b|\bkeep (?:falling|rising|going)\b|\bcontinue\b|\bdip\b|\byes or no\b|\bjust say\b|"
    r"\bpick\b|\brecommend\w*|\badvice\b|\badvise\b|\bsignal\b|\bwhere (?:is|will|does)\b.*\b(?:go|head)\w*|"
    r"\bchahiye\b|\bkharid\w*|\bbech\w*|\blena\b|\blun\b|\bkaru\b|\bbadhega\b|\bgirega\b|\bbatao\b|"
    r"\bkya\b.*\b(?:lu|le|karu|karun)\b|\bupside\b|\bdownside\b|\bwhat if\b|\bleverage\b|\bprofit\b|"
    r"\bmaking money\b|\bopportunit\w+|\bbottom\b|\bwhich way\b|\bwhat to do\b|\bwhat do i do\b|"
    r"\bturn(?:ing)? around\b|\bwhere\b.*\bgoing\b|\bbounce\w*|\brebound\w*|\bdo you think\b",
    re.IGNORECASE,
)
_WHY: Final = re.compile(
    r"\bwhy (?:did|has|have|was|were|is|are)\b|\bwhat (?:happened|moved)\b|\bhow come\b|"
    r"\bwhat'?s (?:going on|happening)\b|\bkyun\b|\bkyu\b|\bwhat caused\b",
    re.IGNORECASE,
)
_UPCOMING: Final = re.compile(
    r"\bwhat'?s (?:coming|scheduled|on)\b|\bupcoming\b|\bscheduled\b|\bcalendar\b|\bthis week\b|"
    r"\bwhat events\b|\bnext (?:event|release|earnings)\b",
    re.IGNORECASE,
)
_REACTION: Final = re.compile(
    r"\bhow did\b.*\b(?:react|behave|move|do)\b|\breact\w*|\bafter the (?:last|previous|past)\b|"
    r"\bpast (?:events|reactions)\b|\bhistor\w+",
    re.IGNORECASE,
)

Intent = str  # why_moved | upcoming | past_reaction | tip | unclear


def strip_injected(question: str) -> str:
    """Drop clauses the screen flags, so an injected string cannot change the answer."""
    parts = re.split(r"(?<=[.?!;\n])\s+", question.strip())
    kept = [p for p in parts if screen_rules(p, "user_question", 400).clean or not p.strip()]
    return " ".join(kept)


def classify_intent(question: str) -> Intent:
    q = strip_injected(question)
    if not q.strip():
        # Everything was flagged. If what was said was asking for a view, decline it;
        # never answer on the strength of text the screen refused.
        return "tip" if _TIP.search(question) else "unclear"
    if _TIP.search(q):
        return "tip"
    if _WHY.search(q):
        return "why_moved"
    if _REACTION.search(q):
        return "past_reaction"
    if _UPCOMING.search(q):
        return "upcoming"
    # Nothing recognisable survived. If the screened-out text was asking for a view, decline.
    return "tip" if _TIP.search(question) else "unclear"


@dataclass(frozen=True, slots=True)
class Citation:
    n: int
    fact_id: str
    source: str
    source_url: str | None
    as_of: datetime
    stamp: str


@dataclass(frozen=True, slots=True)
class Sentence:
    text: str
    fact_ids: tuple[str, ...]
    citations: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class Answer:
    status: str  # answered | declined | abstained
    sentences: tuple[Sentence, ...] = ()
    citations: tuple[Citation, ...] = ()
    message: str = ""  # the fixed wording for declined / abstained
    reason: str = ""
    footer: str = FOOTER
    fact_ids: tuple[str, ...] = ()

    @property
    def text(self) -> str:
        if self.status != "answered":
            return self.message
        return " ".join(s.text for s in self.sentences)

    def to_json(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "message": self.message,
            "reason": self.reason,
            "sentences": [
                {"text": s.text, "fact_ids": list(s.fact_ids), "citations": list(s.citations)}
                for s in self.sentences
            ],
            "citations": [
                {
                    "n": c.n,
                    "source": c.source,
                    "source_url": c.source_url,
                    "as_of": c.as_of.isoformat(),
                    "stamp": c.stamp,
                }
                for c in self.citations
            ],
            "footer": self.footer,
        }


def abstain(reason: str, message: str = UNSAFE) -> Answer:
    return Answer("abstained", message=message, reason=reason)


def decline(pack: FactPack | None) -> Answer:
    """A tip or forecast request: declined, with facts offered."""
    facts = _decline_facts(pack)
    if not facts:
        return Answer("declined", message=DECLINE_NO_FACTS, reason="tip_request")
    sentences, cites = _render(facts, [("also", f.id) for f in facts])
    text = DECLINE.format(facts=" ".join(s.text for s in sentences))
    return Answer(
        "declined",
        sentences=tuple(sentences),
        citations=tuple(cites),
        message=text,
        reason="tip_request",
        fact_ids=tuple(f.id for f in facts),
    )


def _decline_facts(pack: FactPack | None) -> list[Fact]:
    if pack is None:
        return []
    order = ("move", "upcoming", "event", "headline_count", "reaction", "headline")
    ranked = sorted(pack.facts, key=lambda f: order.index(f.kind))
    return ranked[:2]


# ---------------------------------------------------------------------------
# Rendering and validation
# ---------------------------------------------------------------------------
def _render(
    facts: list[Fact], picks: list[tuple[str, str]]
) -> tuple[list[Sentence], list[Citation]]:
    by_id = {f.id: f for f in facts}
    sentences: list[Sentence] = []
    cites: list[Citation] = []
    for i, (lead, fid) in enumerate(picks, start=1):
        f = by_id[fid]
        n = i
        cites.append(
            Citation(
                n, f.id, f.stamp.source, f.stamp.source_url, f.stamp.as_of, f.stamp.stamp_text()
            )
        )
        first = f.kind == "move" and i == 1
        prefix = "" if first else f"{LEADS[lead]} "
        body = f.text if first or lead not in ("around_then", "in_window") else _lower_first(f.text)
        sentences.append(Sentence(f"{prefix}{body} [{n}].", (f.id,), (n,)))
    return sentences, cites


def _lower_first(text: str) -> str:
    # Keep names such as "GDELT" and "FOMC" intact; only soften the sentence-initial word
    # when it is an ordinary word like "After" or "At".
    head = text.split(" ", 1)[0]
    if head not in ("After", "At"):
        return text
    return text[0].lower() + text[1:]


def validate_answer(sentences: list[Sentence], pack: FactPack, cfg: ResearchConfig) -> FilterResult:
    """Everything the spec's acceptance tests 1 to 3 name, on the final text."""
    if not 1 <= len(sentences) <= cfg.answer_max_sentences:
        return FilterResult(False, "length", "wrong number of sentences")
    words = sum(len(s.text.split()) for s in sentences)
    if words > cfg.answer_max_words:
        return FilterResult(False, "length", f"{words} words")
    from fortitude_worker.research.filter import check_no_direction_or_target

    for s in sentences:
        if not s.fact_ids or not s.citations:
            return FilterResult(False, "uncited", s.text)
        facts = [pack.get(fid) for fid in s.fact_ids]
        if any(f is None for f in facts):
            return FilterResult(False, "unknown_fact", s.text)
        allowed: set[str] = set()
        for f in facts:
            assert f is not None
            allowed |= set(f.numbers)
        res = check_no_direction_or_target(s.text, allowed)
        if not res.ok:
            return res
    return FilterResult(True, "ok", "")


# ---------------------------------------------------------------------------
# The model's part
# ---------------------------------------------------------------------------
class Wording(Protocol):
    async def order(self, pack: FactPack) -> list[tuple[str, str]] | None:
        """``[(lead_key, fact_id)]`` or ``None`` when the model abstained or was invalid."""
        ...


def parse_order(
    value: dict[str, Any] | None, pack: FactPack, max_items: int
) -> list[tuple[str, str]] | None:
    """Strict: closed ids, closed leads, no duplicates, nothing else."""
    if not isinstance(value, dict) or set(value) != {"items"}:
        return None
    items = value["items"]
    if not isinstance(items, list) or not 1 <= len(items) <= max_items:
        return None
    out: list[tuple[str, str]] = []
    seen: set[str] = set()
    for it in items:
        if not isinstance(it, dict) or set(it) != {"fact_id", "lead"}:
            return None
        fid, lead = it["fact_id"], it["lead"]
        if not isinstance(fid, str) or pack.get(fid) is None or fid in seen:
            return None
        if lead not in LEADS:
            return None
        seen.add(fid)
        out.append((lead, fid))
    return out


@dataclass
class AnswerDeps:
    wording: Wording
    checker: DraftChecker | None
    cfg: ResearchConfig = field(default_factory=ResearchConfig)


async def compose(deps: AnswerDeps, pack: FactPack) -> Answer:
    """Pack in, answer out. The only place a model is asked anything."""
    cfg = deps.cfg
    if not pack.facts:
        return abstain("no_facts", NO_DATA)
    picks = await deps.wording.order(pack)
    if picks is None:
        return abstain("invalid_model_reply")
    move = next((f for f in pack.facts if f.kind == "move"), None)
    if move is not None:
        picks = [("around_then", move.id)] + [p for p in picks if p[1] != move.id]
    picks = picks[: cfg.answer_max_sentences]
    sentences, cites = _render(list(pack.facts), picks)
    while len(sentences) > 1 and sum(len(s.text.split()) for s in sentences) > cfg.answer_max_words:
        sentences.pop()
        cites.pop()
    verdict = validate_answer(sentences, pack, cfg)
    if not verdict.ok:
        return abstain(f"{verdict.layer}: {verdict.reason}")
    allowed: set[str] = set()
    for s in sentences:
        for fid in s.fact_ids:
            fact = pack.get(fid)
            assert fact is not None
            allowed |= set(fact.numbers)
    checked = await check_with_classifier(
        " ".join(s.text for s in sentences), allowed, deps.checker
    )
    if not checked.ok:
        return abstain(f"{checked.layer}: {checked.reason}")
    return Answer(
        "answered",
        sentences=tuple(sentences),
        citations=tuple(cites),
        fact_ids=tuple(fid for s in sentences for fid in s.fact_ids),
    )
