"""'Why did this happen' (C1, O3, Y2), S28.

The readout is **one query** (``queries/order_trace.sql``) that returns one jsonb
document over ``trade_cards``, ``orders``, ``order_transitions`` and
``audit_events`` plus the rows that hang off them. This module turns that
document into seven sections of fixed sentences. It joins nothing, calls no
model, and writes nothing but the ``why_opened`` event.

Sections, in order: Cause, Card, Approval, Risk checks, Orders and states,
Fills and costs, Result.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from datetime import datetime
from pathlib import Path
from typing import Any, Final
from uuid import UUID

from fortitude_api import copy
from fortitude_api.context import Ctx, ServiceError
from fortitude_api.store import UserTx
from fortitude_core.audit import Mode
from fortitude_core.money import Paise, format_paise
from fortitude_core.timeutil import IST
from fortitude_engine.orders.result import net_result_paise

__all__ = ["SECTIONS", "TRACE_SQL", "build_trace", "open_why"]

TRACE_SQL: Final = (Path(__file__).parent / "queries" / "order_trace.sql").read_text(
    encoding="utf-8"
)

SECTIONS: Final = (
    "Cause",
    "Card",
    "Approval",
    "Risk checks",
    "Orders and states",
    "Fills and costs",
    "Result",
)

# Assumption: what the order engine writes as a transition cause when the
# system, not a card, closed something. Anything else with no card is
# "Cause not recorded".
_STOP_CAUSES: Final = frozenset({"stop_button", "stop", "user_pressed_stop"})
_FORCED_CAUSES: Final = frozenset({"forced_close", "liquidation", "forced"})
#: A close order's own causes (``OrderEngine.close_position``): his tap on one
#: position, or Close everything.
_CLOSE_CAUSES: Final[dict[str, str]] = {
    "tap": copy.WHY_CAUSE_CLOSE_TAP,
    "stop_all": copy.WHY_CAUSE_CLOSE_ALL,
}
_STOP_MOVE_ACTIONS: Final = frozenset({"stop.moved", "stop.move_refused"})
_VENUE_WORD = re.compile(r"\bdelta(?: exchange)?\b", re.I)

_MODE: Final[dict[str, Mode]] = {
    "manual": "manual",
    "chart": "chart",
    "strategy": "strategy",
    "rules": "rules",
    "agent": "agent",
    "link_image": "link_image",
    "news": "news",
}


def _t(value: str | datetime | None) -> str:
    if value is None:
        return ""
    moment = datetime.fromisoformat(value) if isinstance(value, str) else value
    return moment.astimezone(IST).strftime("%d %b %H:%M")


def _hm(value: str | datetime | None) -> str:
    if value is None:
        return ""
    moment = datetime.fromisoformat(value) if isinstance(value, str) else value
    return moment.astimezone(IST).strftime("%H:%M")


def _rs(paise: int) -> str:
    return format_paise(Paise(paise))


def _clean(text: str) -> str:
    return _VENUE_WORD.sub("live prices", text)


def _target(doc: Mapping[str, Any]) -> Mapping[str, Any] | None:
    """The order the page was opened on."""
    orders: Sequence[Mapping[str, Any]] = doc.get("orders") or []
    wanted = str(doc.get("order_id"))
    return next((o for o in orders if str(o.get("id")) == wanted), None)


def _is_close(doc: Mapping[str, Any]) -> bool:
    target = _target(doc)
    return not doc.get("card") and target is not None and target.get("role") == "close"


def _cause(doc: Mapping[str, Any]) -> tuple[list[str], bool]:
    card = doc.get("card")
    transitions: Sequence[Mapping[str, Any]] = doc.get("transitions") or []
    if card:
        owner = card.get("owner_kind")
        source = card.get("source_kind")
        run = doc.get("run") or {}
        if owner == "strategy_run" and run.get("name"):
            asked = card.get("approval_kind") != "mandate"
            line = (copy.WHY_CAUSE_RUN_ASKED if asked else copy.WHY_CAUSE_RUN_AUTOMATIC).format(
                noun=run["noun"], name=run["name"]
            )
        elif card.get("approval_kind") == "mandate":
            line = copy.WHY_CAUSE_MANDATE
        elif source == "rules":
            line = copy.WHY_CAUSE_RULE
        elif owner == "strategy_run" or source == "strategy":
            line = copy.WHY_CAUSE_STRATEGY
        elif owner == "agent" or source == "agent":
            line = copy.WHY_CAUSE_AGENT
        else:
            line = copy.WHY_CAUSE_TAP
        lines = [line]
        words = (doc.get("receipt") or {}).get("user_words")
        if words:
            lines.append(copy.WHY_HIS_WORDS.format(words=words))
        return lines, True
    if _is_close(doc):
        # A close has no card: its cause is on its own transitions.
        target = _target(doc) or {}
        for tr in transitions:
            if tr.get("client_order_id") == target.get("client_order_id"):
                if tr.get("cause") == "rule":
                    return [_closed_by_rule(doc, tr["at"])], True
                said = _CLOSE_CAUSES.get(str(tr.get("cause")))
                if said is not None:
                    return [said.format(time=_hm(tr["at"]))], True
    for tr in transitions:
        cause = tr.get("cause")
        if cause in _STOP_CAUSES:
            return [copy.WHY_CAUSE_STOP_BUTTON.format(time=_hm(tr["at"]))], True
        if cause in _FORCED_CAUSES:
            return [copy.WHY_CAUSE_FORCED.format(time=_hm(tr["at"]))], True
    return [copy.WHY_CAUSE_MISSING], False


def _closed_by_rule(doc: Mapping[str, Any], at: str | datetime) -> str:
    run = doc.get("run") or {}
    if not run.get("name"):
        return copy.WHY_CAUSE_EXIT_RULE.format(time=_hm(at))
    return copy.WHY_CAUSE_RUN_CLOSED.format(noun=run["noun"], name=run["name"], time=_hm(at))


def build_trace(doc: Mapping[str, Any]) -> dict[str, Any]:
    """The page, from the one document. Pure: the same document gives the same page."""
    orders: Sequence[Mapping[str, Any]] = doc.get("orders") or []
    fills: Sequence[Mapping[str, Any]] = doc.get("fills") or []
    card = doc.get("card")
    body = doc.get("card_body") or {}
    receipt = doc.get("receipt")
    sections: list[dict[str, Any]] = []

    cause_lines, recorded = _cause(doc)
    sections.append({"title": SECTIONS[0], "lines": cause_lines})

    entry = next((o for o in orders if o["role"] == "entry"), orders[0] if orders else None)
    if card and entry:
        loss = _rs(int(card["max_loss_paise"]))
        lines = [copy.WHY_CARD.format(side=card["side"], instrument=entry["instrument"], loss=loss)]
        if body.get("sentence"):
            lines.append(str(body["sentence"]))
    elif recorded and _is_close(doc):
        lines = [copy.WHY_CLOSE_NO_CARD]
    else:
        lines = [copy.WHY_CAUSE_MISSING]
    sections.append({"title": SECTIONS[1], "lines": lines})

    if card and card.get("approved_at"):
        kind = "mandate" if card.get("approval_kind") == "mandate" else "tap"
        who = "A mandate you signed approved it" if kind == "mandate" else "You approved it"
        lines = [f"{who} at {_t(card['approved_at'])}."]
        if receipt and receipt.get("created_at"):
            lines.append(f"Your receipt was saved at {_t(receipt['created_at'])}.")
    elif recorded and _is_close(doc):
        by_rule = any(t.get("cause") == "rule" for t in doc.get("transitions") or [])
        lines = [copy.WHY_CLOSE_BY_RULE if by_rule else copy.WHY_CLOSE_NO_APPROVAL]
    else:
        lines = [copy.WHY_CAUSE_MISSING]
    sections.append({"title": SECTIONS[2], "lines": lines})

    checks: list[str] = []
    for run in doc.get("risk_checks") or []:
        # A stop move is checked on the same card, twice like an order, and its
        # runs are stored beside the entry's. They belong to the stop-move
        # timeline below, not to the entry's own checks.
        if _is_stop_move_run(run):
            continue
        for r in run.get("results") or []:
            n = r.get("check")
            line = (copy.WHY_CHECK_PASSED if r.get("passed") else copy.WHY_CHECK_BLOCKED).format(
                n=n
            )
            if r.get("message"):
                line = f"{line} {r['message']}"
            checks.append(_clean(line) + f" ({run.get('phase', '').replace('_', ' ')})")
    sections.append({"title": SECTIONS[3], "lines": checks})

    state_lines: list[str] = []
    by_order: dict[str, list[Mapping[str, Any]]] = {}
    for tr in doc.get("transitions") or []:
        by_order.setdefault(tr["client_order_id"], []).append(tr)
    for o in orders:
        head = f"{o['client_order_id']}: {o['role']}, {o['order_type'].replace('_', ' ')}"
        if (
            o["role"] == "entry"
            and o["filled_contracts"] < o["size_contracts"]
            and (o["filled_contracts"] > 0)
        ):
            head += ". " + copy.WHY_FILLED_PART.format(
                filled=o["filled_contracts"], size=o["size_contracts"]
            )
        state_lines.append(head)
        for tr in by_order.get(o["client_order_id"], []):
            state_lines.append(f"  {_t(tr['at'])}: {tr['to_state']} ({tr['cause']})")
    stop_moves = _stop_moves(doc)
    state_lines += [_stop_move_line(move) for move in stop_moves]
    for n in doc.get("nudges") or []:
        if n.get("name") == "nudge_shown":
            state_lines.append(copy.WHY_NUDGE.format(name=(n.get("props") or {}).get("nudge", "")))
    sections.append({"title": SECTIONS[4], "lines": state_lines})

    fill_lines = []
    fees = 0
    for f in fills:
        fees += int(f["fee_paise"])
        fill_lines.append(
            f"{f['client_order_id']}: {f['size_contracts']} at {f['price']}, "
            f"{f['liquidity']}, fee {_rs(int(f['fee_paise']))}"
        )
    pos = doc.get("position")
    if fills:
        # The result below counts GST on the fees as a cost, so the total here
        # carries it too; otherwise the two sections disagree by the GST.
        gst = int((pos or {}).get("gst_paise") or 0)
        if gst:
            fill_lines.append(f"Fees so far: {_rs(fees + gst)}, with {_rs(gst)} of it GST.")
        else:
            fill_lines.append(f"Fees so far: {_rs(fees)}.")
    sections.append({"title": SECTIONS[5], "lines": fill_lines})

    if pos is None:
        result_lines = [copy.WHY_OPEN_PROTECTED] if not fills else []
        result_paise: int | None = None
    elif pos["closed"]:
        # The trade's net - the function the close preview and the close reply
        # use - not the gross price move, which left both fees out.
        gross = int(pos["realised_paise"])
        fees = int(pos.get("fees_paise") or 0) + int(pos.get("gst_paise") or 0)
        funding = int(pos.get("funding_paise") or 0)
        result_paise = net_result_paise(realised=gross, fees=fees, gst=0, funding=funding)
        result_lines = [copy.WHY_RESULT_CLOSED.format(amount=_rs(result_paise))]
        if fees or funding:
            result_lines.append(
                copy.WHY_RESULT_PARTS.format(gross=_rs(gross), fees=_rs(fees), funding=_rs(funding))
            )
    else:
        result_paise = int(pos["unrealised_paise"])
        result_lines = [
            copy.WHY_OPEN_PROTECTED if pos["protected"] else copy.WHY_OPEN_UNPROTECTED,
            copy.WHY_RESULT.format(amount=_rs(result_paise)),
        ]
    sections.append({"title": SECTIONS[6], "lines": result_lines})

    mode: Mode = _MODE.get((card or {}).get("source_kind", ""), "none")
    return {
        "order_id": str(doc["order_id"]),
        "cause_recorded": recorded,
        "mode": mode,
        "result_paise": result_paise,
        "sections": sections,
        "stop_moves": stop_moves,
    }


def _is_stop_move_run(run: Mapping[str, Any]) -> bool:
    """True for a ``risk_checks`` row written by ``check_stop_move``.

    Those rows are told apart by what only they carry: the "closer is never
    blocked" pass, or a per-trade check with the stop's ``new_loss_paise``.
    """
    for r in run.get("results") or []:
        if r.get("name") == "stop_closer_never_blocked":
            return True
        if "new_loss_paise" in (r.get("values") or {}):
            return True
    return False


def _stop_moves(doc: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Every stop move on this trade, made or refused, from its audit rows (rule 6)."""
    out: list[dict[str, Any]] = []
    for row in doc.get("audit") or []:
        if row.get("action") not in _STOP_MOVE_ACTIONS:
            continue
        inputs = row.get("inputs") or {}
        refused = row.get("action") == "stop.move_refused"
        out.append(
            {
                "at": row.get("ts"),
                "from_price": inputs.get("from"),
                "to_price": inputs.get("to"),
                "previous_at_risk_paise": inputs.get("previous_at_risk_paise"),
                "at_risk_paise": inputs.get("at_risk_paise"),
                "verdict": "refused" if refused else "passed",
            }
        )
    return out


def _whole(paise: object) -> str:
    if isinstance(paise, int):
        return format_paise(Paise(paise), whole=True)
    return "an unknown amount"


def _stop_move_line(move: Mapping[str, Any]) -> str:
    if move["verdict"] == "refused":
        return copy.WHY_STOP_MOVE_REFUSED.format(
            time=_t(move["at"]), new=move["to_price"], after=_whole(move["at_risk_paise"])
        )
    return copy.WHY_STOP_MOVED.format(
        time=_t(move["at"]),
        old=move["from_price"],
        new=move["to_price"],
        before=_whole(move["previous_at_risk_paise"]),
        after=_whole(move["at_risk_paise"]),
    )


async def open_why(ctx: Ctx, tx: UserTx, order_ref: str) -> dict[str, Any]:
    """S28. Another trader's order and a made-up id are the same answer."""
    doc = await tx.order_trace(order_ref)
    if doc is None:
        raise ServiceError(404, copy.NOT_FOUND, code="not_found")
    trace = build_trace(doc)
    await tx.emit(
        "why_opened",
        mode=trace["mode"],
        screen_id="S28",
        props={"order_id": trace["order_id"]},
    )
    return trace


def split_ref(order_ref: str) -> tuple[UUID | None, str]:
    """An order is named by its uuid or by its Fortitude id (FT-1124-0047)."""
    try:
        return UUID(order_ref), order_ref
    except ValueError:
        return None, order_ref
