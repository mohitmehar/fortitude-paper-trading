"""G5: his answer to "How do you decide?" sets his home screen and first trade.

The table is the PRD's, verbatim. ``home_route`` is the function Module 4
calls; it reads nothing but his stored answer.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

from fortitude_core.audit import StartingPoint

__all__ = ["DECIDE_ANSWERS", "ROUTES", "Route", "home_route", "starting_point_for"]

DECIDE_ANSWERS: Final = ("charts", "news", "research", "link", "strategy")


@dataclass(frozen=True, slots=True)
class Route:
    home: str
    home_screen: str
    first_trade: str
    first_trade_screen: str


ROUTES: Final[dict[str, Route]] = {
    "charts": Route("gold_chart", "S12", "chart_trading", "S12"),
    "news": Route("headlines", "S16", "news_view", "S16"),
    "research": Route("research_view", "S16", "news_view", "S16"),
    # Chart trading until set-up from a link arrives (next build).
    "link": Route("chart_trading", "S12", "chart_trading", "S12"),
    "strategy": Route("strategy_marketplace", "S17", "strategy_on_paper", "S17"),
}

_FALLBACK: Final = Route("gold_chart", "S12", "chart_trading", "S12")


def home_route(answer: str | None, unbuilt: tuple[str, ...] = ()) -> tuple[dict[str, str], bool]:
    """The home screen and first-trade path for ``answer``.

    Returns ``(route, fell_back)``. A target screen that is not built yet falls
    back to the chart (S12) and the caller logs ``route_fallback``. With no
    answer yet the chart is the safe default.
    """
    route = ROUTES.get(answer or "", _FALLBACK)
    fell_back = False
    home, first = (route.home, route.home_screen), (route.first_trade, route.first_trade_screen)
    if route.home_screen in unbuilt:
        home, fell_back = (_FALLBACK.home, _FALLBACK.home_screen), True
    if route.first_trade_screen in unbuilt:
        first, fell_back = (_FALLBACK.first_trade, _FALLBACK.first_trade_screen), True
    return (
        {
            "home": home[0],
            "home_screen": home[1],
            "first_trade": first[0],
            "first_trade_screen": first[1],
        },
        fell_back,
    )


def starting_point_for(answer: str) -> StartingPoint:
    if answer not in DECIDE_ANSWERS:
        raise ValueError(f"unknown answer {answer!r}")
    # Every answer is itself a valid StartingPoint.
    return answer  # type: ignore[return-value]
