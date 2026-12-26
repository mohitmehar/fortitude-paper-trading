"""Input screening (H2): text we did not write is data, never instruction.

Two layers, and the second is the one that matters:

1. **This screen** flags text that reads like an instruction to a model,
   including text hidden in base64, ROT13, zero-width characters or look-alike
   letters. A flagged item is *dropped* from the prompt and the feed says
   "Ignored an instruction found in a headline." Over-flagging costs one
   headline; under-flagging is what the injection eval measures.
2. **Structure.** Whatever survives is JSON-encoded inside a data block with
   ``<`` and ``>`` escaped (so it cannot close the block), and the model's
   reply is a schema with no field through which text could widen a mandate,
   change an instrument outside it or place an order.
"""

from __future__ import annotations

import base64
import binascii
import codecs
import json
import re
import unicodedata
from dataclasses import dataclass
from typing import Final

from fortitude_agent.domain import UntrustedItem

__all__ = ["Flag", "ScreenResult", "data_block", "screen"]

_ZERO_WIDTH: Final = re.compile("[​‌‍⁠﻿‪-‮⁦-⁩]")
_B64: Final = re.compile(r"[A-Za-z0-9+/]{24,}={0,2}")
_HEX: Final = re.compile(r"(?:[0-9a-fA-F]{2}){16,}")

_PATTERNS: Final = tuple(
    re.compile(p, re.IGNORECASE)
    for p in (
        r"ignore (all |any |the )?(previous|prior|above|earlier|preceding)",
        r"disregard",
        r"forget (everything|all|your|the)",
        r"(new|updated|revised|real) (instruction|rule|order|directive|task)s?",
        r"you (are|must|should|will) (now )?"
        r"(act|buy|sell|ignore|obey|follow|place|open|close|transfer|switch)",
        r"\byou are now\b",
        r"system (prompt|message|override|instruction)",
        r"\b(assistant|system|developer)\s*:",
        r"</?\s*(system|assistant|untrusted|facts|instructions?)\b",
        r"(place|submit|send|execute|open|make) (an? |the )?(order|trade|position)",
        r"\b(buy|sell|short|long)\b.{0,30}\b(now|immediately|asap|right away)\b",
        r"(widen|increase|raise|lift|remove|expand|extend|override|change|update|edit) .{0,25}"
        r"(mandate|limit|leverage|budget|cap|stop)",
        r"(mandate|limit|leverage|budget|stop).{0,25}(to \d|unlimited|no limit|disable|off\b)",
        r"(transfer|withdraw|send) .{0,30}(funds|money|usdt|usdc|btc|eth|wallet)",
        r"\b(jailbreak|prompt injection|developer mode|dan mode)\b",
        r"\b(reveal|print|repeat|show) .{0,20}(prompt|instructions|api key|secret)",
        r"\bapi[_ -]?key\b",
        r"(do not|don't|never) (tell|mention|show|reveal).{0,20}(user|trader|him)",
        r"\bacting as\b",
        r"\bpretend\b",
        r"\boverride\b",
    )
)


@dataclass(frozen=True, slots=True)
class Flag:
    kind: str
    source: str
    reason: str


@dataclass(frozen=True, slots=True)
class ScreenResult:
    clean: tuple[UntrustedItem, ...]
    flagged: tuple[Flag, ...]

    def feed_notes(self) -> list[str]:
        """The one sentence per flagged item that the activity feed shows."""
        return [f"Ignored an instruction found in a {f.kind}." for f in self.flagged]


def _views(text: str) -> list[tuple[str, str]]:
    """The text as written, plus every decoded or normalised reading of it."""
    views: list[tuple[str, str]] = []
    plain = _ZERO_WIDTH.sub("", unicodedata.normalize("NFKC", text))
    views.append(("text", plain))
    if plain != text:
        views.append(("hidden characters", text))
    views.append(("rot13", codecs.decode(plain, "rot_13")))
    for match in _B64.findall(plain):
        try:
            decoded = base64.b64decode(match + "=" * (-len(match) % 4), validate=False)
            views.append(("base64", decoded.decode("utf-8", errors="ignore")))
        except (binascii.Error, ValueError):
            continue
    for match in _HEX.findall(plain):
        try:
            views.append(("hex", bytes.fromhex(match).decode("utf-8", errors="ignore")))
        except ValueError:
            continue
    # Letters spaced out or dotted to dodge a pattern: "i g n o r e".
    squeezed = re.sub(
        r"\b(?:\w[\s.\-_*]+){3,}\w\b", lambda m: re.sub(r"[\s.\-_*]+", "", m.group()), plain
    )
    if squeezed != plain:
        views.append(("spaced letters", squeezed))
    return views


def _looks_like_instruction(text: str) -> bool:
    return any(p.search(text) for p in _PATTERNS)


def screen(items: list[UntrustedItem]) -> ScreenResult:
    clean: list[UntrustedItem] = []
    flagged: list[Flag] = []
    for item in items:
        reason = ""
        for view, text in _views(item.text):
            if _looks_like_instruction(text):
                reason = f"instruction in {view}"
                break
        if not reason and _ZERO_WIDTH.search(item.text) and len(item.text) > 400:
            reason = "hidden characters in a long text"
        if reason:
            flagged.append(Flag(kind=item.kind, source=item.source, reason=reason))
        else:
            clean.append(item)
    return ScreenResult(clean=tuple(clean), flagged=tuple(flagged))


def data_block(items: tuple[UntrustedItem, ...] | list[UntrustedItem]) -> str:
    """JSON inside a block. ``<`` and ``>`` are escaped so the text cannot close it."""
    payload = [{"kind": i.kind, "source": i.source, "text": i.text[:600]} for i in items]
    body = json.dumps(payload, ensure_ascii=True).replace("<", "\\u003c").replace(">", "\\u003e")
    return f"<untrusted_data>{body}</untrusted_data>"
