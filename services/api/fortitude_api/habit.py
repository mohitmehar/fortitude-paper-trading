"""The habit profile reset (T12, S32).

**A soft clear, not a delete.** The DELETE grant was refused on purpose: the row
that explains a past nudge stays. ``trade_pattern_tags.cleared_at`` is the
mechanism, ``fortitude_app`` holds UPDATE on that one column and nothing else,
and the profile counts ``where cleared_at is null``. His fills are not touched.

The audit row is written in the same transaction as the stamp (rule 6).
"""

from __future__ import annotations

from typing import Any

from fortitude_api import copy
from fortitude_api.context import Ctx
from fortitude_api.onboarding import require_gate_complete
from fortitude_api.store import UserTx
from fortitude_core.audit import Actor, Subject

__all__ = ["clear_habit_profile"]


async def clear_habit_profile(ctx: Ctx, tx: UserTx) -> dict[str, Any]:
    await require_gate_complete(ctx, tx)
    now = ctx.now()
    cleared = dict(await tx.clear_habit_profile(now))
    total = sum(cleared.values())
    if total:
        await tx.audit(
            actor=Actor("user", str(tx.user_id)),
            action="habit_profile.cleared",
            subject=Subject("habit_profile", str(tx.user_id)),
            inputs={},
            payload={"cleared": cleared, "total": total, "at": now.isoformat()},
            user_id=tx.user_id,
        )
        await tx.emit("habit_profile_cleared", screen_id="S32", props={"total": total})
    return {
        "cleared": cleared,
        "total": total,
        "message": copy.HABIT_CLEARED if total else copy.HABIT_NOTHING,
    }
