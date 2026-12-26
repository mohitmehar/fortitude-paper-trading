"""'Sona kitna hai?': Hindi words, in Roman or Devanagari letters, read as English ones.

Code swaps a short list of words for the English ones the router already knows,
so "sona kitna hai" takes the same path as "gold how much is". Nothing is
translated for show: the swapped text is only read by code, and the model is
given his own words. A word that is also an English one ("to", "do", "me",
"dam") is left alone, and "kal" is too, because it is both yesterday and tomorrow.

Asking for a tip or for Kisa to act is declined in Hindi exactly as in English
(:func:`asks_for_a_tip`, :func:`asks_to_act`): reading more words must not open a
way round the no-advice line.
"""

from __future__ import annotations

import re
from typing import Final

__all__ = ["asks_for_a_tip", "asks_to_act", "in_english"]


def _any(words: str) -> re.Pattern[str]:
    # Not ``\b``: a Devanagari vowel sign is not a word character, so ``\b`` would
    # end a word in the middle of it.
    return re.compile(rf"(?<![\w\u0900-\u097f])(?:{words})(?![\w\u0900-\u097f])", re.I)


#: In this order: a phrase before the words inside it.
_WORDS: Final[tuple[tuple[re.Pattern[str], str], ...]] = tuple(
    (_any(words), english)
    for words, english in (
        (r"sona|sonaa|sone|सोना|सोने", "gold"),
        (r"chandi|chaandi|चांदी|चाँदी", "silver"),
        (r"(?:kaccha|kachcha|kachha|कच्चा|कच्चे) (?:tel|तेल)|tel|तेल", "oil"),
        (r"bhav|bhaav|daam|keemat|kimat|qeemat|भाव|दाम|कीमत|क़ीमत", "price"),
        (r"nuksan|nuksaan|ghata|ghaata|नुकसान|घाटा", "loss"),
        (r"munafa|munaafa|fayda|faida|मुनाफा|मुनाफ़ा|फायदा", "profit"),
        (
            r"(?:market|bazaar|bazar|बाजार|बाज़ार) (?:ka )?"
            r"(?:kais[aei](?: chal rah[aie])?|कैसा|haal)(?: (?:hai|h|है))?",
            "market update",
        ),
        (r"bazaar|bazar|बाजार|बाज़ार", "market"),
        (r"kaisa chal rah[aie] (?:hai|h)|kya haal (?:hai|h)?|haal chaal|ka haal|haal", "update"),
        (r"kitn[aei]|कितना|कितने|कितनी", "how much"),
        (r"kyu|kyun|kyon|kyo|क्यों|क्यूं", "why"),
        (r"kya|क्या", "what"),
        (r"kais[aei]|कैसा|कैसे|कैसी", "how"),
        (r"mer[aei]|मेरा|मेरे|मेरी", "my"),
        (r"mujhe|मुझे", "i"),
        (r"agar|yadi|अगर|यदि", "if"),
        (r"aaj|आज", "today"),
        (r"abhi|अभी", "now"),
        (r"gir(?:a|e|i|ta|ega|egi)?(?: (?:gaya|gayi|jaye|jaaye|jata|raha))?|गिरा|गिरे|गिर", "falls"),
        (
            r"(?:badh|chadh)(?:a|e|i|ta|ega|egi)?(?: (?:gaya|gayi|jaye|jaaye|jata|raha))?"
            r"|बढ़ा|बढ़े|बढ़",
            "rises",
        ),
        (r"(?:pahunch|pahuch)(?:a|e|i|ta|ega)?(?: (?:gaya|jaye|jaaye))?", "reaches"),
        (r"upar|uper|ऊपर", "up"),
        (r"neeche|नीचे", "down"),
        (r"kab|कब", "when"),
        (r"khul(?:a|e|i|ta|ega|egi)", "open"),
        (r"batao|bata do|bataiye|bataye|dikhao|dikha do|बताओ|बताइए", "tell me"),
        (r"hoga|hogi|honge|होगा|होगी", "would be"),
        (r"hai|hain|है|हैं", "is"),
        (r"ka|ke|ki|का|के|की", "of"),
        (r"aur|और", "and"),
        (r"bhai|yaar|zara|ji|भाई", " "),
    )
)

_CONDITION: Final = _any(r"agar|yadi|अगर|यदि|if")
#: "Kharidna chahiye?", "kya lu?", "sahi time hai?".
_TIP: Final = _any(
    r"\w+na (?:chahiye|chaiye)|\S+ना चाहिए|(?:kharid|khareed|bech)(?:u|un|oon|na|ne)|"
    r"le lu|le lun|lena|kya (?:lu|lun|loon|kharid\w*|bech\w*)|sahi (?:time|samay|rahega|hai)|salah|"
    r"खरीदूं|खरीदूँ|बेचूं|बेचूँ|खरीदना|बेचना"
)
#: "Upar jayega?", "badhega ya girega?": a forecast, unless it follows an "if".
_FUTURE: Final = _any(
    r"(?:upar|uper|neeche|niche|ऊपर|नीचे) (?:jaa?yega|jaa?ega|jaa?yegi|jaa?egi|जाएगा|जाएगी)|"
    r"(?:badh|chadh|gir)(?:ega|egi)|बढ़ेगा|बढ़ेगी|गिरेगा|गिरेगी"
)
#: "Mera sona bech do", "kharid lo", "band kar do".
_ACT: Final = _any(
    r"(?:bech|kharid|khareed) (?:do|de|dena|lo|le|dijiye)|(?:becho|kharido|khareedo)|"
    r"(?:band|cancel|close|exit) kar (?:do|de|dena|dijiye)|बेच दो|खरीद लो|खरीदो|बेचो|बंद कर दो"
)


def in_english(question: str) -> str:
    """``question`` with the Hindi words code knows swapped for English ones."""
    out = question
    for words, english in _WORDS:
        out = words.sub(english, out)
    return out if out == question else " ".join(out.split())


def asks_for_a_tip(question: str) -> bool:
    if _TIP.search(question):
        return True
    return bool(_FUTURE.search(question)) and not _CONDITION.search(question)


def asks_to_act(question: str) -> bool:
    return bool(_ACT.search(question))
