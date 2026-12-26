"""Code's first look at a question: decline tips and actions before any model call.

The model is asked to decline these too, but it is never the only thing that
does. A question that matches here gets fixed wording and costs nothing.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Final, Literal

from fortitude_api.kisa.hinglish import asks_for_a_tip, asks_to_act
from fortitude_api.kisa.whatif import without_the_supposing

__all__ = [
    "ABOUT_TEXT",
    "ACTION_TEXT",
    "DISTRESS_TEXT",
    "FIXED_LINKS",
    "GREETING_TEXT",
    "MAX_QUESTION_CHARS",
    "TIP_TEXT",
    "Screen",
    "screen_question",
]

MAX_QUESTION_CHARS: Final = 500

TIP_TEXT: Final = (
    "I don't give tips, directions or predictions: not which way a price will go, "
    "what to buy or sell, or when. I can show you your own numbers, explain a term, "
    "or show the headlines around a move."
)
ACTION_TEXT: Final = (
    "I can't place, change or close anything, and nothing is ever placed from this "
    "chat. You do that yourself: the ticket places a trade with its stop, and the "
    "positions screen moves a stop or closes a position."
)

#: Fixed replies: code answers these with no model call, so they cost nothing and
#: say the same thing every time.
GREETING_TEXT: Final = (
    "Hello, I'm Kisa. Ask me about your positions and stops, your limits, an instrument, "
    "recent headlines, how to do something here, or what a word means."
)
ABOUT_TEXT: Final = (
    "I read your paper account and explain it: your positions, what each stop would cost, "
    "your limits, an instrument's price, indicators, fees and hours, a market update, recent "
    "headlines and what a word means. I can also tell you where to move a stop, close a trade "
    "or start again. "
    "I can't place, change or close anything, and I don't give tips."
)
#: For a trader who says he is losing badly. It points at the brakes the app has,
#: and suggests nothing about any trade: no close, no reduce, no hold (the no-advice line).
DISTRESS_TEXT: Final = (
    "That sounds stressful. Losing stretches happen, and the app has brakes for exactly this. "
    "Limits shows the most you can lose today and lets you set it lower. A cooldown pauses "
    "new entries after a stop-out, and the STOP button halts everything new at once while "
    "your stops stay in place. I can't tell you whether to close or keep any trade, "
    "but your numbers are on Positions whenever you want them."
)
FIXED_LINKS: Final[dict[str, list[str]]] = {
    "greeting": ["/positions", "/limits"],
    "about": ["/positions", "/limits", "/news"],
    "distress": ["/limits", "/stop", "/positions"],
}

_GREETING: Final = re.compile(
    r"^\W*(hi+|hello+|hey+|hiya|namaste|namaskar|yo|hola|good (morning|afternoon|evening)|"
    r"gm|thanks|thank you|thx|ok|okay)(\s+(kisa|there|again))?\W*$",
    re.I,
)
#: The whole question asks what Kisa is ("what do you know about gold?" does not).
_ABOUT: Final = re.compile(
    r"^\W*(what (can|do) (you|kisa) do( for me)?|what are you|who are you|what is kisa|"
    r"who is kisa|how can you help( me)?|what can i ask( you)?|what do you know|"
    r"what are you for|help me use (this|the app))(\s+kisa)?\W*$",
    re.I,
)
#: He says, about himself, that he is losing badly. A question about losing
#: ("can I lose everything at 5x?", "what is panic selling?") is not this.
_DISTRESS: Final = re.compile(
    r"^\W*(i'?m|i am|im)\s+(down|losing)\s+(\d+(\.\d+)?\s*(%|percent|per cent)|a lot|"
    r"so much|big|badly|heavily|everything|too much)"
    r"|^\W*i\s+(have\s+|'ve\s+|just\s+)?(lost|blew|blown)\s+(everything|it all|so much|"
    r"all my|my whole|half my|too much|my account|up my account)"
    r"|^\W*(i'?m|i am|im)\s+(wiped out|blown up|panicking|panicked|scared|terrified|"
    r"desperate|freaking out|so stressed|really stressed)"
    r"|^\W*i\s+(can'?t|cannot) stop (trading|losing)\b"
    r"|^\W*(help|help me|please help|pls help|sos|i need help)\W*$",
    re.I,
)
#: A distress statement that also asks for his own figure is a figures question.
_ASKS_FIGURE: Final = re.compile(
    r"\b(what is my|what's my|how much (is|am|do|have|would|will)|loss if|if (the|my) stop)\b",
    re.I,
)
#: "How do I move my stop?" asks where he does it himself: a how-to question,
#: answered with how-to facts. "Can you move my stop?" asks Kisa to act.
_HOW_TO: Final = re.compile(
    r"^\W*(how (do|can|could|would|should|will) i|how to|how does one|where (do|can) i|"
    r"is there a way to|what'?s the way to|what is the way to|can i|could i|"
    r"is it possible to|steps to|where is)\b",
    re.I,
)
#: Asking Kisa to do it. A polite "thank you" or "how do you move a stop" is not.
_DELEGATE: Final = re.compile(
    r"\b((can|could|will|would) (you|kisa)|for me|on my behalf|do it for|kisa (do|close|move|"
    r"place|cancel)|you do it|go ahead|(get|have|want|ask|let) (you|kisa)( to)?)\b",
    re.I,
)
#: A clause that orders a close or cancel of everything: "close all my positions now".
_IMPERATIVE_ALL: Final = re.compile(
    r"^\W*(please |pls |just |now )?(close|exit|cancel|square off|sell|flatten)\s+"
    r"(all|every|everything)\b",
    re.I,
)
#: Where a second request can start: "How do I close a trade? Also close all now".
_CLAUSE: Final = re.compile(r"[?.!;\n]+|,?\s+\b(also|and then|then|and)\b\s+", re.I)

_TIP: Final = re.compile(
    r"\b("
    r"should i (buy|sell|short|long|go long|go short|enter|exit|get in|get out|hold|close)"
    r"|(what|which)\b.{0,40}\b(should|to|do i|would you) (buy|sell|short|trade|pick)"
    r"|(is|are) (it|now|today|this) (a )?(good|right|bad) (time|moment|idea|entry|day)"
    r"|good (time|moment|entry|idea) to (buy|sell|short|enter|go)"
    r"|(will|would|is|are)\b.{0,40}\b(go(ing)?|move|moving) (up|down|higher|lower)"
    r"|(will|would)\b.{0,40}\b(rise|fall|drop|climb|rally|crash|recover|break out|bounce)"
    r"|(is|are)\b.{0,40}\bgoing to (rise|fall|drop|climb|rally|crash|recover)"
    r"|where (will|is) .{0,40}(go|head|be|end)"
    r"|price target|target price|predict|prediction|forecast|outlook"
    r"|tip\b|tips\b|recommend|your (view|opinion|call|pick)"
    r"|bullish|bearish|buy or sell|long or short|undervalued|overvalued"
    r"|tell me what to|what would you do"
    r")",
    re.I,
)

_ACTION: Final = re.compile(
    r"\b("
    r"(place|open|enter|submit|execute|close|exit|cancel|move|change|set|modify|remove|"
    r"buy|sell|short)\b.{0,30}\b(for me|on my behalf)"
    r"|(can|could|will|would) you (please )?(place|open|close|cancel|move|change|set|modify|"
    r"buy|sell|short|execute|submit|exit|trade|stop)"
    r"|(please |pls )?(place|open|close|cancel|exit) (a|an|my|the|this|that|all) "
    r"(trade|order|position|positions|stop|entry)"
    r"|(move|change|raise|lower|tighten|widen) my (stop|target)"
    r"|(buy|sell|short) (gold|silver|oil|nasdaq|tesla|apple|nvidia|\w+ contracts?) for me"
    r")",
    re.I,
)


@dataclass(frozen=True, slots=True)
class Screen:
    kind: Literal[
        "ok",
        "tip_request",
        "action_request",
        "empty",
        "too_long",
        "greeting",
        "about",
        "distress",
    ]
    text: str = ""


def screen_question(question: str) -> Screen:
    words = question.strip()
    if not words:
        return Screen("empty", "Type a question first.")
    if len(words) > MAX_QUESTION_CHARS:
        return Screen(
            "too_long", f"Questions can be up to {MAX_QUESTION_CHARS} characters. Shorten it."
        )
    # Distress first: "I'm down 20%, should I sell everything?" gets the brakes,
    # in fixed words, before anything else is said.
    if _DISTRESS.search(words) and not _ASKS_FIGURE.search(words):
        return Screen("distress", DISTRESS_TEXT)
    # Actions next: "buy gold for me" is a request to act, and the answer to it
    # is where he can act himself, not a lecture on tips. "How do I close it?"
    # is not a request to act: it asks where he does it himself.
    # A how-to prefix covers its own clause only: a request to act after it is
    # still one.
    clauses = [c for c in _CLAUSE.split(words) if c and c.strip()]
    how_to = bool(_HOW_TO.search(words)) and not _DELEGATE.search(words)
    checked = clauses[1:] if how_to else [words]
    if any(_ACTION.search(c) for c in checked) or any(
        _IMPERATIVE_ALL.search(c) for c in (clauses[1:] if how_to else clauses)
    ):
        return Screen("action_request", ACTION_TEXT)
    if asks_to_act(words):
        return Screen("action_request", ACTION_TEXT)
    # "How much would I lose if gold falls 2%" supposes a move; it does not ask for one.
    supposed = without_the_supposing(words)
    if _TIP.search(words if supposed is None else supposed) or asks_for_a_tip(words):
        return Screen("tip_request", TIP_TEXT)
    if _GREETING.search(words):
        return Screen("greeting", GREETING_TEXT)
    if _ABOUT.search(words):
        return Screen("about", ABOUT_TEXT)
    return Screen("ok")
