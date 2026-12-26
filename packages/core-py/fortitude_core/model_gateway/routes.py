"""Task-to-tier routing, loaded from a file so a change needs no release.

Spec 01's acceptance test 5, second half: "changing the routing file changes the
model with no code change."

**Tiers, not model IDs.** The file says a task is ``large`` or ``small``; the
actual model IDs come from config (``ANTHROPIC_MODEL_LARGE``,
``ANTHROPIC_MODEL_SMALL``). That split matters because the two change for
different reasons and at different rates: a model ID moves when a provider
deprecates one, which is a deploy; a task's tier moves when the day-3 test says
the cheaper model is good enough for it, which is a product decision.

**An unknown task routes to ``large`` and not to ``small``.** The default is the
expensive answer on purpose. A task nobody has classified is a task nobody has
measured, and getting a read-back from the small model because it was missing
from this file is a worse outcome than a slightly larger bill.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from fortitude_core.model_gateway.types import Tier

__all__ = ["DEFAULT_ROUTES_PATH", "ModelRoutes", "RouteError", "TaskRoute"]

DEFAULT_ROUTES_PATH: Final = Path(__file__).with_name("routes.json")


class RouteError(RuntimeError):
    """The routing file is missing or unusable. Raised at start-up."""


@dataclass(frozen=True, slots=True)
class TaskRoute:
    task: str
    tier: Tier
    agent_task: bool = False
    """True for the thesis agent's own calls.

    Decides two things: that the call may draw on D4's agent reserve, and that
    it abstains past the cap instead of falling back to the small model.
    """


@dataclass(frozen=True, slots=True)
class ModelRoutes:
    version: str
    default_tier: Tier
    tasks: dict[str, TaskRoute]

    @classmethod
    def load(cls, path: Path | str = DEFAULT_ROUTES_PATH) -> ModelRoutes:
        file = Path(path)
        try:
            raw: Any = json.loads(file.read_text(encoding="utf-8"))
        except FileNotFoundError as error:
            raise RouteError(
                f"no routing file at {file}. Config AI_MODEL_ROUTES_PATH points here, "
                "and without it every task would route to the same model."
            ) from error
        except json.JSONDecodeError as error:
            raise RouteError(f"{file} is not valid JSON: {error}") from error

        if not isinstance(raw, dict):
            raise RouteError(f"{file} must hold an object")

        default = _tier(raw.get("default_tier", "large"), "default_tier")
        tasks: dict[str, TaskRoute] = {}

        entries = raw.get("tasks") or {}
        if not isinstance(entries, dict):
            raise RouteError(f"{file}: 'tasks' must be an object")

        for name, entry in entries.items():
            if not isinstance(entry, dict):
                raise RouteError(f"{file}: task {name!r} must be an object")
            tasks[name] = TaskRoute(
                task=name,
                tier=_tier(entry.get("tier", default.value), f"tasks.{name}.tier"),
                agent_task=bool(entry.get("agent_task", False)),
            )

        return cls(
            version=str(raw.get("version", "unversioned")),
            default_tier=default,
            tasks=tasks,
        )

    def for_task(self, task: str) -> TaskRoute:
        """The route for ``task``, or the default tier if it is not listed.

        The default is deliberately the expensive tier: see the module
        docstring. An unlisted task is an unmeasured task.
        """
        route = self.tasks.get(task)
        if route is not None:
            return route
        return TaskRoute(task=task, tier=self.default_tier, agent_task=False)


def _tier(value: object, where: str) -> Tier:
    try:
        return Tier(str(value))
    except ValueError as error:
        raise RouteError(
            f"{where} is {value!r}; expected 'large' or 'small'. The routing file "
            "names tiers, not model IDs - those are in config."
        ) from error
