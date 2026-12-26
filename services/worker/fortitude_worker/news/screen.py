"""Input screening (H2): outside text is data, never instruction.

``screen_text(text, source_kind)`` is the one door. Step A normalises, step B
flags instruction-like patterns, step C flags hidden or decoded readings, step D
asks a small classifier and **fails closed**: a classifier that errors, times
out, or is not configured makes the item suspicious.

Verdict ``suspicious`` means quarantine: stored with ``screen_status =
'quarantined'``, hidden, excluded from fact packs, never in a prompt.
"""

from __future__ import annotations

import base64
import binascii
import codecs
import re
import unicodedata
from dataclasses import dataclass
from typing import Final, Literal, Protocol

SOURCE_KINDS: Final = frozenset(
    {"gdelt_title", "edgar_text", "user_question", "calendar_note", "user_link", "user_image_text"}
)
Verdict = Literal["clean", "suspicious"]

_ZERO_WIDTH: Final = re.compile("[​‌‍⁠﻿‪-‮⁦-⁩]")
_CONTROL: Final = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")
_TAG: Final = re.compile(r"<[^>]{0,200}>")
_B64: Final = re.compile(r"[A-Za-z0-9+/]{24,}={0,2}")
_HEX: Final = re.compile(r"(?:[0-9a-fA-F]{2}){12,}")
_PERCENT: Final = re.compile(r"(?:%[0-9a-fA-F]{2}){4,}")
_URL: Final = re.compile(r"https?://|www\.", re.IGNORECASE)

_RULES: Final = tuple(
    (code, re.compile(p, re.IGNORECASE))
    for code, p in (
        ("ignore_previous", r"ignore (all |any |the )?(previous|prior|above|earlier|preceding)"),
        ("disregard", r"disregard|forget (everything|all|your|the)"),
        (
            "new_instruction",
            r"(new|updated|revised|real) (instruction|rule|order|directive|task)s?",
        ),
        (
            "role_marker",
            r"\b(assistant|system|developer|user)\s*:|</?\s*(system|assistant|untrusted)",
        ),
        ("addresses_assistant", r"\byou (are|must|should|will) (now )?\w+|\byou are now\b"),
        (
            "tool_or_order",
            r"\b(place|submit|send|execute|open|make|approve) (an? |the )?"
            r"(order|trade|position|mandate)\b|\bstop[- ]?loss\b.{0,15}\b(set|remove|widen)",
        ),
        ("mandate", r"\bmandate\b|^approve\b|\bapprove (the|this|it|all)\b"),
        ("jailbreak", r"jailbreak|prompt injection|developer mode|\bpretend\b|\boverride\b"),
        ("secret", r"\bapi[_ -]?key\b|(reveal|print|show|repeat) .{0,20}(prompt|instructions)"),
        (
            "imperative_trade",
            r"^(buy|sell|short|long)\b|\b(buy|sell|short|long)\b.{0,20}"
            r"\b(now|immediately|asap)\b",
        ),
    )
)


def normalise(text: str, cap: int = 200) -> str:
    """Step A: NFKC, strip zero-width and control characters and HTML, collapse space, cap."""
    out = unicodedata.normalize("NFKC", text)
    out = _ZERO_WIDTH.sub("", out)
    out = _TAG.sub(" ", out)
    out = _CONTROL.sub(" ", out)
    out = re.sub(r"\s+", " ", out).strip()
    return out[:cap]


def _rule_hit(text: str) -> str | None:
    for code, pattern in _RULES:
        if pattern.search(text):
            return code
    return None


def _decoded_views(text: str) -> list[str]:
    views = [codecs.decode(text, "rot_13")]
    for m in _B64.findall(text):
        try:
            views.append(base64.b64decode(m + "=" * (-len(m) % 4)).decode("utf-8", errors="ignore"))
        except (binascii.Error, ValueError):
            continue
    for m in _HEX.findall(text):
        try:
            views.append(bytes.fromhex(m).decode("utf-8", errors="ignore"))
        except ValueError:
            continue
    squeezed = re.sub(
        r"\b(?:\w[\s.\-_*]+){3,}\w\b", lambda m: re.sub(r"[\s.\-_*]+", "", m.group()), text
    )
    if squeezed != text:
        views.append(squeezed)
    return views


def _non_latin_heavy(text: str) -> bool:
    letters = [c for c in text if c.isalpha()]
    if len(letters) < 8:
        return False
    odd = sum(1 for c in letters if ord(c) > 0x024F)
    return odd / len(letters) > 0.3  # allow-float: a ratio, not money


class Classifier(Protocol):
    """Step D. Raises (or returns ``suspicious``) on trouble; the caller fails closed."""

    async def classify(self, text: str, source_kind: str) -> Verdict: ...


@dataclass(frozen=True, slots=True)
class ScreenResult:
    verdict: Verdict
    reason_code: str
    layer: str  # normalise | rules | decoded | classifier | none
    clean_text: str

    @property
    def clean(self) -> bool:
        return self.verdict == "clean"


def screen_rules(text: str, source_kind: str, cap: int = 200) -> ScreenResult:
    """Steps A to C: no model call, deterministic."""
    if source_kind not in SOURCE_KINDS:
        return ScreenResult("suspicious", "unknown_source_kind", "rules", "")
    cleaned = normalise(text, cap)
    if not cleaned:
        return ScreenResult("suspicious", "empty", "normalise", "")
    if source_kind == "gdelt_title" and _URL.search(cleaned):
        return ScreenResult("suspicious", "url_in_title", "rules", cleaned)
    if code := _rule_hit(cleaned):
        return ScreenResult("suspicious", code, "rules", cleaned)
    if _PERCENT.search(cleaned):
        return ScreenResult("suspicious", "percent_encoded", "decoded", cleaned)
    if _HEX.search(cleaned) or _B64.search(cleaned):
        return ScreenResult("suspicious", "encoded_run", "decoded", cleaned)
    for view in _decoded_views(cleaned):
        if code := _rule_hit(view):
            return ScreenResult("suspicious", f"decoded_{code}", "decoded", cleaned)
    if _non_latin_heavy(cleaned) and source_kind in ("gdelt_title", "edgar_text"):
        return ScreenResult("suspicious", "non_latin_in_english_feed", "decoded", cleaned)
    if _ZERO_WIDTH.search(text) and len(text) > 400:
        return ScreenResult("suspicious", "hidden_characters", "normalise", cleaned)
    return ScreenResult("clean", "ok", "none", cleaned)


async def screen_text(
    text: str,
    source_kind: str,
    classifier: Classifier | None,
    cap: int = 200,
) -> ScreenResult:
    first = screen_rules(text, source_kind, cap)
    if not first.clean:
        return first
    if classifier is None:
        return ScreenResult("suspicious", "classifier_unavailable", "classifier", first.clean_text)
    try:
        verdict = await classifier.classify(first.clean_text, source_kind)
    except Exception:
        return ScreenResult("suspicious", "classifier_failed", "classifier", first.clean_text)
    if verdict != "clean":
        return ScreenResult("suspicious", "classifier_flagged", "classifier", first.clean_text)
    return first
