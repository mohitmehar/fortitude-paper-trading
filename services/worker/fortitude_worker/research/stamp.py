"""``Stamped``: no figure exists without a source and a time (spec 05, stamping).

Construction fails without them, so "a value with no source time is not
rendered" is a property of the type and not a thing a screen has to remember.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from fortitude_core.timeutil import format_ist, is_aware


@dataclass(frozen=True, slots=True)
class Stamped[T]:
    value: T
    unit: str
    source: str
    source_url: str | None
    as_of: datetime
    fetched_at: datetime

    def __post_init__(self) -> None:
        if not self.source.strip():
            raise ValueError("a figure needs a source")
        if not (is_aware(self.as_of) and is_aware(self.fetched_at)):
            raise ValueError("a figure needs a timezone-aware as-of and fetched-at time")
        if self.source_url is not None and not self.source_url.startswith("https://"):
            raise ValueError("a source link must be https")

    def stamp_text(self) -> str:
        return f"{self.source} · {format_ist(self.as_of)}"

    def to_json(self) -> dict[str, Any]:
        return {
            "value": str(self.value),
            "unit": self.unit,
            "source": self.source,
            "source_url": self.source_url,
            "as_of": self.as_of.isoformat(),
            "fetched_at": self.fetched_at.isoformat(),
            "stamp": self.stamp_text(),
        }
