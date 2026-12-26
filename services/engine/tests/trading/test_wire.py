"""Every trade result survives the trip to JSON and back exactly.

The api and the engine are two processes now (ADR 0012), so every view the
trade service returns crosses the bridge. A sample of each is built from its own
type hints - so a field added later is covered without editing this file - and
must come back equal, Decimals digit for digit.
"""

from __future__ import annotations

import dataclasses
import json
import types
import typing
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, Literal, Union, get_args, get_origin, get_type_hints
from uuid import UUID

import pytest

from fortitude_engine.trading import models, wire
from fortitude_engine.trading.bridge import BRIDGED, result_type
from fortitude_engine.trading.service import TradeService
from fortitude_engine.trading.stopodds import StopOdds

WHEN = datetime(2026, 11, 27, 6, 30, 15, 123456, tzinfo=UTC)
ID = UUID("6f1c2d3e-4a5b-4c6d-8e9f-0a1b2c3d4e5f")


def sample(tp: Any) -> Any:
    supertype = getattr(tp, "__supertype__", None)
    if supertype is not None:
        return tp(sample(supertype))
    origin = get_origin(tp)
    if origin is Union or origin is types.UnionType:
        return sample(next(a for a in get_args(tp) if a is not type(None)))
    if origin is Literal:
        return get_args(tp)[-1]
    if origin is tuple:
        args = get_args(tp)
        if len(args) == 2 and args[1] is Ellipsis:
            return (sample(args[0]), sample(args[0]))
        return tuple(sample(a) for a in args)
    if origin is list:
        return [sample(get_args(tp)[0])]
    if origin is dict:
        k, v = get_args(tp)
        return {sample(k): sample(v)}
    if tp is bool:
        return True
    if tp is int:
        return 123_456_789_012
    if tp is str:
        return "gold ₹"
    if tp is Decimal:
        return Decimal("2034.123456789012345678")
    if tp is datetime:
        return WHEN
    if tp is UUID:
        return ID
    if dataclasses.is_dataclass(tp):
        hints = get_type_hints(tp)
        return tp(**{f.name: sample(hints[f.name]) for f in dataclasses.fields(tp)})
    raise TypeError(tp)


VIEWS = [
    getattr(models, name)
    for name in models.__all__
    if dataclasses.is_dataclass(getattr(models, name))
] + [StopOdds]


@pytest.mark.parametrize("cls", VIEWS, ids=lambda c: c.__name__)
def test_every_view_round_trips_exactly(cls: type) -> None:
    value = sample(cls)
    over_the_wire = json.loads(json.dumps(wire.encode(value)))
    assert wire.decode(cls, over_the_wire) == value


@pytest.mark.parametrize("method", sorted(BRIDGED))
def test_every_bridged_method_has_a_decodable_result_and_arguments(method: str) -> None:
    returned = result_type(TradeService, method)
    value = sample(returned)
    assert wire.decode(returned, json.loads(json.dumps(wire.encode(value)))) == value
    hints = get_type_hints(getattr(TradeService, method))
    for name, tp in hints.items():
        if name in ("return", "user_id"):
            continue
        arg = sample(tp)
        assert wire.decode(tp, json.loads(json.dumps(wire.encode(arg)))) == arg


def test_a_decimal_crosses_as_text_never_as_a_float() -> None:
    assert wire.encode(Decimal("0.1")) == "0.1"
    with pytest.raises(TypeError):
        wire.decode(Decimal, 0.1)


def test_a_naive_time_is_refused_both_ways() -> None:
    with pytest.raises(TypeError):
        wire.encode(datetime(2026, 11, 27, 6, 30))  # noqa: DTZ001 - the point of the test
    with pytest.raises(ValueError, match="naive"):
        wire.decode(datetime, "2026-11-27T06:30:00")


def test_a_bool_is_not_an_int_and_a_literal_is_checked() -> None:
    with pytest.raises(TypeError):
        wire.decode(int, True)
    with pytest.raises(ValueError, match="not one of"):
        wire.decode(typing.Literal["long", "short"], "sideways")
