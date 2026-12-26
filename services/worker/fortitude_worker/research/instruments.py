"""What Module 5 knows about each of the eight beta instruments.

Display words say what the instrument tracks and never name the venue (rule 9).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Final


@dataclass(frozen=True, slots=True)
class Meta:
    symbol: str
    word: str  # used in sentences: "Gold fell 1.8%"
    in_title: str  # a headline is about this instrument when its title matches this
    cik: str | None = None
    fred: tuple[str, ...] = ()
    event_kinds: tuple[str, ...] = ()
    title_needs: str = ""  # and, when set, its title matches this too
    title_never: str = ""  # and never this


#: Gold and silver are also medals, jewellery, thefts and mining companies. A headline
#: about the metal's price nearly always carries one of these words, and one about the
#: rest nearly always carries one of the others. Tuned on 128 of the source's files
#: (110,000 articles, 22 to 26 Dec 2026).
_METAL_NEEDS: Final = (
    r"\b(?:prices?|priced|pricing|rates?|futures|spot|comex|mcx|ounces?|oz|tola|bullion|xau(?:usd)?|"
    r"xag(?:usd)?|etfs?|dollar|yields?|fed|inflation|cpi|treasur(?:y|ies)|investors?|technicals?|"
    r"analysis|outlook|forecast|rally|rallies|rebounds?|slumps?|slides?|slips?|sinks?|tumbles?|"
    r"plunges?|crash(?:es)?|falls?|drops?|declines?|dips?|sheds?|loses|losses|eases?|steady|steadies|"
    r"rises?|gains?|climbs?|jumps?|surges?|soars?|advances?|edges?|settles?|holds|hovers?|"
    r"retreats?|weakens?|firms?|low|high|bulls?|bears?|safe[- ]haven)\b"
)
_METAL_NEVER: Final = (
    r"\b(?:medal(?:s|ist|lists?)?|olympics?|championships?|trophy|awards?|wins|winners?|jewell?ery|"
    r"jewell?er|ornaments?|necklace|rings?|chain|coins?|theft|thief|thieves|stolen|robbery|robbers?|"
    r"burglary|heist|loot(?:ed)?|smuggl\w*|seiz\w*|arrest\w*|police|customs|mines?|miners?|"
    r"mining|drill\w*|drilling|intersects?|metres|meters|assays?|resource estimate|feasibility|"
    r"g/t|corp|corporation|inc|ltd|limited|plc|project|acquisition|private placement|"
    r"gold coast|gold loans?|gold cards?|gold rush|gold ira|gold star|gold standard|gold cup|"
    r"silver (?:alert|star|spring|springs|screen|lining|carp|bells?|band|dollar city|medal|line)|"
    r"black gold|golden|lawsuit)\b"
)

#: Company listing notices, not the index.
_NASDAQ_NEVER: Final = (
    r"\b(?:compliance|non-?compliance|minimum bid|delist\w*|listing|uplisting|ipo|lists on)\b"
)
#: Most Apple headlines are phone tips, deals and television: keep the company's business.
_APPLE_NEEDS: Final = (
    r"\b(?:aapl|stocks?|shares?|earnings|revenue|investors?|analysts?|wall street|nvidia|"
    r"magnificent (?:seven|7)|market (?:cap|value|share)|antitrust|tariffs?|price target|"
    r"suppliers?|shipments|(?:iphone|mac|china|apple(?:'s)?) sales|sales beat|"
    r"iphone (?:demand|production|exports?|prices?))\b"
)
_APPLE_NEVER: Final = r"\b(?:apple (?:tv|music|martin|pie|arcade|podcasts?)|for sale|deals?)\b"
_NVIDIA_NEVER: Final = r"\b(?:geforce|rtx|gtx|drivers?|laptops?|shield)\b"
_TESLA_NEVER: Final = r"\b(?:nikola tesla|tesla coils?)\b"

_STOCK_FRED: Final = ("DGS10", "DFF", "UNRATE", "CPIAUCSL")
_STOCK_EVENTS: Final = ("FOMC", "CPI", "earnings")

_METAS: Final = (
    Meta(
        "XAUTUSD",
        "Gold",
        r"\b(?:gold|bullion)\b",
        None,
        ("DGS10", "DTWEXBGS", "T10YIE"),
        ("FOMC", "CPI"),
        _METAL_NEEDS,
        _METAL_NEVER,
    ),
    Meta(
        "SLVONUSD",
        "Silver",
        r"\bsilver\b",
        None,
        ("DGS10", "DTWEXBGS", "T10YIE"),
        ("FOMC", "CPI"),
        _METAL_NEEDS,
        _METAL_NEVER,
    ),
    Meta(
        "OILUSD",
        "Oil",
        r"\b(?:crude (?:oil|prices?|futures|output|exports?|imports?|supply|stocks?|inventories)|"
        r"brent (?:crude|oil|futures|prices?|spot|above|below|near|tops|rises|falls|climbs|slips|"
        r"gains|drops|jumps|steady|settles|surges|slides|holds|spikes)|wti|opec|oil (?:prices?|"
        r"futures|markets?|benchmarks?|supply|output|rises|falls|climbs|slips|gains|drops|jumps|"
        r"surges|soars|slides|steady|steadies|settles))\b",
        None,
        ("DCOILWTICO", "DTWEXBGS"),
        ("EIA", "FOMC"),
    ),
    Meta(
        "QQQBUSD",
        "The Nasdaq 100",
        r"\bnasdaq\b(?! ?:)",
        None,
        _STOCK_FRED,
        _STOCK_EVENTS,
        title_never=_NASDAQ_NEVER,
    ),
    Meta(
        "SPYBUSD",
        "The S&P 500",
        r"\bs ?& ?p ?500\b|\bs and p 500\b",
        None,
        _STOCK_FRED,
        _STOCK_EVENTS,
    ),
    Meta(
        "NVDABUSD",
        "Nvidia",
        r"\bnvidia\b",
        "0001045810",
        _STOCK_FRED,
        _STOCK_EVENTS,
        title_never=_NVIDIA_NEVER,
    ),
    Meta(
        "TSLABUSD",
        "Tesla",
        r"\btesla\b",
        "0001318605",
        _STOCK_FRED,
        _STOCK_EVENTS,
        title_never=_TESLA_NEVER,
    ),
    Meta(
        "AAPLBUSD",
        "Apple",
        r"\b(?:apple|iphones?|aapl)\b",
        "0000320193",
        _STOCK_FRED,
        _STOCK_EVENTS,
        _APPLE_NEEDS,
        _APPLE_NEVER,
    ),
)
META: Final[dict[str, Meta]] = {m.symbol: m for m in _METAS}


def _names(meta: Meta, text: str) -> bool:
    return (
        re.search(meta.in_title, text, re.I) is not None
        and (not meta.title_needs or re.search(meta.title_needs, text, re.I) is not None)
        and (not meta.title_never or re.search(meta.title_never, text, re.I) is None)
    )


def instruments_in_title(title: str, symbols: tuple[str, ...]) -> tuple[str, ...]:
    """Which of ``symbols`` a headline names. The source's files hold every subject,
    so the title is what says whose headline it is; one naming none is left out."""
    text = title.replace("\u2019", "'")
    return tuple(s for s in symbols if _names(META[s], text))


# (Assumption) the index names' heavyweights, tracked by the weekly calendar curation.
HEAVYWEIGHTS: Final = ("NVDA", "AAPL", "MSFT", "AMZN", "GOOGL", "META", "TSLA")
