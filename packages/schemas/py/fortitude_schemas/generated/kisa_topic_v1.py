# Generated from packages/schemas/json/kisa_topic.v1.json by `make gen-schemas`. Do not edit.

from __future__ import annotations

from enum import Enum
from pydantic import BaseModel, ConfigDict


class Topic(Enum):
    price = "price"
    move = "move"
    market_update = "market_update"
    my_account = "my_account"
    my_positions = "my_positions"
    my_results = "my_results"
    my_orders = "my_orders"
    my_limits = "my_limits"
    calendar = "calendar"
    market_hours = "market_hours"
    news = "news"
    how_the_app_works = "how_the_app_works"
    advice = "advice"
    action = "action"
    other = "other"


class Market(Enum):
    gold = "gold"
    silver = "silver"
    oil = "oil"
    nasdaq_100 = "nasdaq 100"
    s_p_500 = "s&p 500"
    nvidia = "nvidia"
    tesla = "tesla"
    apple = "apple"
    none = "none"


class KisaTopic(BaseModel):
    """
    What the model may return when code could not tell what a question to Kisa is about: one topic and one market, each from a fixed list. Code maps the topic to read-only tools. A reply that fails this schema is ignored (rule 4).
    """

    model_config = ConfigDict(
        extra="forbid",
    )
    topic: Topic
    market: Market
