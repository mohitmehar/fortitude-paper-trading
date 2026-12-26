# ruff: noqa: E501 (the lexicon patterns are long on purpose)
"""Never a cause, a direction or a target (D6, H3).

Layer 1 is structural and lives in ``answer.py``: the model writes no sentence.
This file is layers 2 and 3, which check what code is about to show anyway, so
that a future template edit or a fact that smuggles in a forecast fails a test
and not a trader.

Layer 2 is a lexicon with past-tense facts allowed ("fell 1.2%") and
interpretation rejected ("support", "resistance", "breakout"). Layer 3 asks a
small model to label the draft; anything but ``facts_only``, or any error,
rejects (fail closed).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Final, Protocol

_MOVE_VERBS: Final = (
    r"rise|fall|drop|climb|rally|surge|jump|slide|slip|sink|tumble|soar|plunge|gain|lose|hit|reach|"
    r"test|break|top|exceed|go up|go down|keep|continue|extend|recover|rebound|bounce|decline|"
    r"increase|decrease|head|trade|stay|remain|push|move|touch|crash|spike|dip"
)
_FORWARD: Final = (
    r"\b(will|would|could|may|might|should|shall|gonna|going to|set to|likely to|expected to|"
    r"poised to|bound to|due to (?:rise|fall)|about to|ready to|on track to|heading (?:for|to)|"
    rf"is to)\b(?:\W+\w+){{0,3}}?\W+(?:{_MOVE_VERBS})\w*"
)

_PATTERNS: Final[tuple[tuple[str, re.Pattern[str]], ...]] = tuple(
    (name, re.compile(p, re.IGNORECASE))
    for name, p in (
        (
            "advice",
            r"\byou should\b|\bshould (?:you|i|we)\b|\bi (?:would |'d )?(?:suggest|recommend|advise)\b|"
            r"\bwe (?:suggest|recommend|advise)\b|\bconsider (?:buying|selling|shorting|going|adding)\b|"
            r"\b(?:buy|sell|short|long)(?:ing)? (?:it|now|more|the dip|gold|silver|oil|nvidia|tesla|apple)\b|"
            r"\bgo(?:ing)? (?:long|short)\b|\bgood (?:time|moment|bet|entry|buy) \b|"
            r"\btime to (?:buy|sell)\b|\bworth (?:buying|selling)\b|\baccumulate\b|\btake profits?\b|"
            r"\bstay away\b|\bbuy the dip\b|\b(?:a )?(?:buy|sell|hold) rating\b",
        ),
        ("forward_looking", _FORWARD),
        (
            "forecast",
            r"\bforecasts?\b|\bpredict\w*|\bprojected\b|\boutlook\b|\bexpects?\b|\banticipat\w+|"
            r"\bbullish\b|\bbearish\b|\bupside\b|\bdownside\b|\bgoing (?:up|down)\b|"
            r"\bhigher from here\b|\blower from here\b|\bnext leg\b",
        ),
        (
            "target",
            r"\btargets?\b|\bprice objective\b|\bcould hit\b|\bto hit \$|\bupside potential\b|"
            r"\bwould reach\b|\bto (?:reach|test) \$|\bsupport\b|\bresistance\b|\bbreakout\b|"
            r"\bbreak out\b|\bprice (?:goal|level to watch)\b",
        ),
        (
            "romanised_hindi",
            r"\bbadhega\b|\bgirega\b|\btutega\b|\bchadhega\b|\bchahiye\b|\bkharid(?:o|na|ein)?\b|"
            r"\bbech(?:o|na)\b",
        ),
    )
)
_CAUSAL: Final = re.compile(
    r"\bbecause\b|\bdue to\b|\bcaused?\b|\bcausing\b|\bas a result\b|\bresult(?:ed|ing)? (?:in|from)\b|"
    r"\bled to\b|\bleading to\b|\bdriven by\b|\bdriv(?:es|ing|e)\b|\bthanks to\b|\btriggered?\b|"
    r"\bsparked?\b|\bprompted?\b|\bon the back of\b|\bowing to\b|\bthe reason\b|\breasons? (?:for|why)\b|"
    r"\bexplains?\b|\bbehind the (?:move|fall|drop|rise|rally)\b|\bamid\b|\bin response to\b|"
    r"\bfuell?ed\b|\bweigh(?:ed|s|ing) on\b|\bboost(?:ed|s)\b|\bhelped\b|\bhurt\b",
    re.IGNORECASE,
)
# Headline-only extras (14 Nov, from the first real GDELT headlines). A publisher's "X
# slides on Y" states a cause just as "because" does, "What Next?" asks for a forecast,
# and "Here What Happened" promises a cause. Left out of fact packs; the news view still
# lists them as published rows.
_DAYWORDS: Final = (
    r"(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday|the (?:day|week|month)|"
    r"jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec|\d)"
)
_HEADLINE_ONLY: Final = re.compile(
    r"\bwhat(?:'s| is)? next\b|\?\s*$|\bwhat happened\b|\bwhat to (?:know|expect|watch)\b|"
    rf"\b(?:{_MOVE_VERBS})\w*\b(?:\W+\w+){{0,6}}?\W+(?:on(?! {_DAYWORDS})|as|after|amid|following|"
    r"over|despite|ahead of|thanks to|as a result)\b",
    re.IGNORECASE,
)
_NUMBER: Final = re.compile(r"(?<![\w.])\d[\d,]*(?:\.\d+)?")
_CITATION: Final = re.compile(r"\[\d+\]")
_QUOTED: Final = re.compile(r"\"[^\"]*\"")


@dataclass(frozen=True, slots=True)
class FilterResult:
    ok: bool
    layer: str  # lexicon | numbers | causal | classifier | ok
    reason: str


class DraftChecker(Protocol):
    async def label(self, draft: str) -> str: ...


def numbers_in(text: str) -> set[str]:
    cleaned = _CITATION.sub("", text)
    return {m.group().replace(",", "").rstrip(".") for m in _NUMBER.finditer(cleaned)}


def strip_quotes(text: str) -> str:
    """Quoted publisher headlines are checked on their own, never as our wording."""
    return _QUOTED.sub('""', text)


def lexicon_hits(text: str) -> list[str]:
    return [name for name, p in _PATTERNS if p.search(text)]


def causal_hit(text: str) -> bool:
    return _CAUSAL.search(text) is not None


def headline_ok(title: str) -> bool:
    """A headline may enter a fact pack only if it states no cause, direction or target."""
    return (
        not lexicon_hits(title) and not causal_hit(title) and _HEADLINE_ONLY.search(title) is None
    )


def check_no_direction_or_target(text: str, allowed_numbers: set[str]) -> FilterResult:
    """Layer 2 (and the cause rule, and 'every number is from the pack').

    ``allowed_numbers`` are the numbers of the facts the text cites.
    """
    ours = strip_quotes(text)
    if hits := lexicon_hits(ours):
        return FilterResult(False, "lexicon", ",".join(hits))
    if causal_hit(ours):
        return FilterResult(False, "causal", "causal wording")
    extra = numbers_in(ours) - allowed_numbers
    if extra:
        return FilterResult(False, "numbers", f"not in the fact pack: {sorted(extra)}")
    return FilterResult(True, "ok", "")


async def check_with_classifier(
    text: str, allowed_numbers: set[str], checker: DraftChecker | None
) -> FilterResult:
    """Layers 2 and 3. No checker, an error, or any label but ``facts_only`` rejects."""
    first = check_no_direction_or_target(text, allowed_numbers)
    if not first.ok:
        return first
    if checker is None:
        return FilterResult(False, "classifier", "no draft checker configured")
    try:
        label = await checker.label(text)
    except Exception:
        return FilterResult(False, "classifier", "draft check failed")
    if label != "facts_only":
        return FilterResult(False, "classifier", f"labelled {label}")
    return FilterResult(True, "ok", "")
