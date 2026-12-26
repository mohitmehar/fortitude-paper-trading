"""'And silver?', 'what about this week?': a follow-up, resolved from his own words.

Rule 3 forbids feeding anything the model wrote back into a prompt, so a
follow-up is resolved from the trader's previous *question* only: his words,
kept by the browser and sent up beside the new one. Nothing Kisa said is
involved. Code decides whether the new question is a follow-up and builds the
question that is routed, screened and asked:

* the instrument carries over unless the new question names one, in which
  case the old one is taken out ("what is my stop on gold?" + "and silver?"
  asks about silver);
* the timeframe and topic carry over, because his old words stay in.

A question that stands on its own (a greeting, a full question with its own
verb) is never joined to the last one.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from typing import Final

__all__ = ["MAX_PREVIOUS_CHARS", "is_follow_up", "resolve_follow_up"]

MAX_PREVIOUS_CHARS: Final = 500

_LEAD: Final = re.compile(
    r"^\W*(and|aur|और|what about|how about|same for|same with|also|ok and|okay and|now for|"
    r"what of)\b",
    re.I,
)
#: Up to three words with no verb of their own: "silver?", "this week?", "for oil".
_SHORT: Final = re.compile(r"^\W*[\w&'-]+(\s+[\w&'-]+){0,2}\W*$")
_HAS_VERB: Final = re.compile(
    r"\b(is|are|was|were|do|does|did|can|could|should|will|would|have|has|had|show|tell|"
    r"explain|move|moved|close|open|buy|sell|mean|means|work|works|hi|hello|hey|thanks)\b",
    re.I,
)


def is_follow_up(question: str) -> bool:
    q = question.strip()
    if not q:
        return False
    if _LEAD.search(q):
        return True
    return bool(_SHORT.search(q)) and not _HAS_VERB.search(q)


def resolve_follow_up(
    question: str,
    previous: str | None,
    symbols: Sequence[str],
    named: Callable[[str, Sequence[str]], list[str]],
    aliases: Callable[[str], list[str]],
) -> str:
    """The question to route and ask: his new words, joined to his last ones if it follows on.

    ``named`` is the router's own way of reading instrument names and
    ``aliases`` the words that name one symbol, so there is one way to read a name.
    """
    if not previous or not previous.strip() or not is_follow_up(question):
        return question
    before = previous.strip()[:MAX_PREVIOUS_CHARS]
    if named(question, symbols):
        for symbol in named(before, symbols):
            for word in sorted(aliases(symbol), key=len, reverse=True):
                before = re.sub(
                    rf"(?<![a-z0-9]){re.escape(word)}(?![a-z0-9])", " ", before, flags=re.I
                )
        before = re.sub(r"\s+", " ", before).strip()
    return f"{before} {question.strip()}"
