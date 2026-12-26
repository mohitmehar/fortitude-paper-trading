"""The alerts a fill raises (N1): "filled", "stop or target hit", "forced close".

Spec 03's alert table names the kinds. Before this module nothing on the
engine's fill path raised any of them - the only writers of ``alerts`` were the
api's daily summary and the kill switch - so a paper trade could fill, stop out
or hit its target and the alerts centre stayed empty (the 17 Nov audit,
FT-1117-0002).

Pure: an order, a position's running result and a display name in, an
:class:`AlertDraft` out. Every figure comes from the
:class:`~fortitude_engine.orders.result.TradeResult` the fill was folded into,
so the rupees in the alert are the rupees ``positions`` holds (rule 3: code
writes every number). The journal stores the draft in the fill's transaction.

Copy says "live prices" and never names the venue (rule 9), and leads with
rupees (rule 1).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Final

from fortitude_core.money import Paise, format_paise
from fortitude_engine.orders.result import TradeResult

__all__ = ["AlertDraft", "close_alert", "filled_alert", "order_link"]

_HIT_TITLE: Final = {"stop": "Stop hit on {name}", "target": "Target hit on {name}"}


@dataclass(frozen=True, slots=True)
class AlertDraft:
    """One row for ``alerts``, before the journal decides whether it is held."""

    kind: str
    title: str
    body: str
    deep_link: str
    dedupe_key: str
    payload: Mapping[str, Any] = field(default_factory=dict)
    critical: bool = False
    ignores_quiet_hours: bool = False


def order_link(client_order_id: str) -> str:
    """The order's own page (S30 opens it). A plain page path, never an endpoint."""
    return f"/orders/{client_order_id}/why"


def _signed(paise: Paise) -> str:
    text = format_paise(paise)
    return f"+{text}" if int(paise) > 0 else text


def filled_alert(*, client_order_id: str, name: str, side: str, result: TradeResult) -> AlertDraft:
    """``order_filled``: his entry is in. Waits for quiet hours to end."""
    costs = Paise(int(result.fees_paise) + int(result.gst_paise))
    return AlertDraft(
        kind="order_filled",
        title=f"{name} {side} filled",
        body=f"Your trade is open. Fees and GST so far {format_paise(costs)}.",
        deep_link=order_link(client_order_id),
        dedupe_key=f"order_filled:{client_order_id}",
        payload={
            "order": client_order_id,
            "instrument": str(result.instrument_id),
            "fees_paise": int(costs),
        },
    )


def close_alert(
    *, entry_client_order_id: str, closing_client_order_id: str, name: str, result: TradeResult
) -> AlertDraft | None:
    """``stop_or_target_hit`` or ``forced_close``, with the rupee result after costs.

    None for a close he made himself (a tap, STOP, a reset): telling him what
    he just did is noise, and the STOP sweep has its own alert.
    """
    reason = result.exit_reason
    net = result.net_paise
    payload = {
        "order": entry_client_order_id,
        "closing_order": closing_client_order_id,
        "instrument": str(result.instrument_id),
        "exit_reason": reason,
        "net_paise": int(net),
    }
    if reason in _HIT_TITLE:
        return AlertDraft(
            kind="stop_or_target_hit",
            title=_HIT_TITLE[reason].format(name=name),
            body=f"Trade closed. Result after costs: {_signed(net)}.",
            deep_link=order_link(entry_client_order_id),
            dedupe_key=f"closed:{closing_client_order_id}",
            payload=payload,
            ignores_quiet_hours=True,
        )
    if reason == "strategy":
        return AlertDraft(
            kind="strategy_exit",
            title=f"{name} closed by its exit rule",
            body=f"Trade closed. Result after costs: {_signed(net)}.",
            deep_link=order_link(entry_client_order_id),
            dedupe_key=f"closed:{closing_client_order_id}",
            payload=payload,
            ignores_quiet_hours=True,
        )
    if reason == "forced":
        return AlertDraft(
            kind="forced_close",
            title=f"{name} was closed for you",
            body=(
                f"There was not enough margin to keep it open. Result after costs: {_signed(net)}."
            ),
            deep_link=order_link(entry_client_order_id),
            dedupe_key=f"closed:{closing_client_order_id}",
            payload=payload,
            critical=True,
            ignores_quiet_hours=True,
        )
    return None
