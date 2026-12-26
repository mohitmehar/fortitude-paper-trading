"""The trade service's results as JSON, and back, for the api-to-engine bridge.

The paper venue has one owner, the engine process (see
:mod:`fortitude_engine.trading.bridge`). The api reaches it over loopback, so
every argument and every result in :mod:`fortitude_engine.trading.models`
crosses as JSON. This module is that translation and nothing else: no HTTP, no
I/O.

It is driven by the dataclasses' own type hints, so a field added to a view
travels without anyone remembering to add it here, and a type it does not know
is a loud ``TypeError`` rather than a value silently turned into a string.

Exactness is the point. ``Decimal`` crosses as its string (never a float, so
``0.1`` stays ``0.1``), paise as JSON integers, times as ISO 8601 with their
offset, ids as strings.
"""

from __future__ import annotations

import dataclasses
import types
import typing
from datetime import datetime
from decimal import Decimal
from functools import cache
from typing import Any, Literal, TypeVar, Union, get_args, get_origin
from uuid import UUID

__all__ = ["decode", "encode"]

T = TypeVar("T")

_NONE = type(None)


def encode(value: Any) -> Any:
    """A JSON-ready copy of ``value`` (dataclasses, tuples, Decimals and so on)."""
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, datetime):
        if value.tzinfo is None:
            raise TypeError("a naive datetime cannot cross the bridge; times are aware UTC")
        return value.isoformat()
    if isinstance(value, UUID):
        return str(value)
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return {f.name: encode(getattr(value, f.name)) for f in dataclasses.fields(value)}
    if isinstance(value, (list, tuple)):
        return [encode(v) for v in value]
    if isinstance(value, dict):
        return {str(k): encode(v) for k, v in value.items()}
    raise TypeError(f"cannot encode {type(value).__name__} for the bridge")


@cache
def _hints(cls: type) -> dict[str, Any]:
    return typing.get_type_hints(cls)


def decode(tp: Any, data: Any) -> Any:
    """``data`` (as :func:`encode` wrote it) back into a value of type ``tp``."""
    supertype = getattr(tp, "__supertype__", None)
    if supertype is not None:  # a NewType such as Paise
        return tp(decode(supertype, data))
    if tp is Any:
        return data
    origin = get_origin(tp)
    if origin is Union or origin is types.UnionType:
        args = get_args(tp)
        if data is None:
            if _NONE in args:
                return None
            raise TypeError(f"None is not a {tp}")
        rest = [a for a in args if a is not _NONE]
        if len(rest) == 1:
            return decode(rest[0], data)
        for candidate in rest:
            try:
                return decode(candidate, data)
            except (TypeError, ValueError):
                continue
        raise TypeError(f"{data!r} is not a {tp}")
    if origin is Literal:
        if data not in get_args(tp):
            raise ValueError(f"{data!r} is not one of {get_args(tp)}")
        return data
    if origin is tuple:
        args = get_args(tp)
        if not isinstance(data, list):
            raise TypeError(f"expected a list for {tp}")
        if len(args) == 2 and args[1] is Ellipsis:
            return tuple(decode(args[0], v) for v in data)
        if len(args) != len(data):
            raise ValueError(f"expected {len(args)} items for {tp}")
        return tuple(decode(a, v) for a, v in zip(args, data, strict=True))
    if origin is list:
        (item,) = get_args(tp)
        if not isinstance(data, list):
            raise TypeError(f"expected a list for {tp}")
        return [decode(item, v) for v in data]
    if origin is dict:
        key, val = get_args(tp)
        if not isinstance(data, dict):
            raise TypeError(f"expected an object for {tp}")
        return {decode(key, k): decode(val, v) for k, v in data.items()}
    if tp is bool:
        if not isinstance(data, bool):
            raise TypeError(f"expected a bool, got {data!r}")
        return data
    if tp is int:
        if isinstance(data, bool) or not isinstance(data, int):
            raise TypeError(f"expected an int, got {data!r}")
        return data
    if tp is str:
        if not isinstance(data, str):
            raise TypeError(f"expected a string, got {data!r}")
        return data
    if tp is Decimal:
        if not isinstance(data, str):
            # A float here would already have lost the exact value.
            raise TypeError(f"a Decimal crosses as a string, got {type(data).__name__}")
        return Decimal(data)
    if tp is datetime:
        parsed = datetime.fromisoformat(data)
        if parsed.tzinfo is None:
            raise ValueError("a naive datetime cannot cross the bridge")
        return parsed
    if tp is UUID:
        return UUID(data)
    if isinstance(tp, type) and dataclasses.is_dataclass(tp):
        if not isinstance(data, dict):
            raise TypeError(f"expected an object for {tp.__name__}")
        hints = _hints(tp)
        kwargs = {
            f.name: decode(hints[f.name], data[f.name])
            for f in dataclasses.fields(tp)
            if f.name in data
        }
        return tp(**kwargs)
    raise TypeError(f"cannot decode {tp!r} from the bridge")
