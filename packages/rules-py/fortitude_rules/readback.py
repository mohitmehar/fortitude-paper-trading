"""Read-back cards, rendered by code from a validated draft (P2, rule 4).

No model text appears here except each case's one-line label. Every number on a
card comes from the draft; amber marks a value he did not give.
"""

from __future__ import annotations

from collections.abc import Mapping
from decimal import Decimal
from typing import Any, Final

from fortitude_core.money import Paise, format_paise
from fortitude_rules.draft import (
    Draft,
    DraftCase,
    Unsupported,
    case_timeframe,
    draft_timeframe,
    pct_text,
    to_spec,
)
from fortitude_rules.vocabulary import (
    INSTRUMENT_NAMES,
    REASON_TEXT,
    SUPPORTED_SUMMARY,
    US_SESSION_INSTRUMENTS,
)
from fortitude_worker.lab.plain import condition_words

__all__ = [
    "DIFFERENT",
    "QUESTIONS",
    "can_confirm",
    "compile_readback",
    "render_card_state",
    "saved_readback",
]

QUESTIONS: Final[Mapping[str, str]] = {
    "instrument": (
        "Which instrument is this for: gold, silver, oil, the Nasdaq 100, the S&P 500, "
        "Nvidia, Tesla or Apple?"
    ),
    "direction": "Should this buy (go long) or sell (go short)?",
}
RSI_NOTE: Final = (
    "RSI is a 0 to 100 gauge of how fast price has moved; below 30 is often called oversold."
)
CLAMP_NOTE: Final = "Risk is capped at 2% of your budget, so it is shown at the cap."
DIFFERENT: Final = "Different from what you asked"


def _rupees(paise: int) -> str:
    return format_paise(Paise(paise), whole=True)


def _pct(value: Decimal) -> str:
    return f"{pct_text(value)}%"


FRAME_WORDS: Final[Mapping[str, str]] = {
    "1d": "daily",
    "1h": "hourly",
    "15m": "15-minute",
}
SESSION_NOTE: Final = (
    "The US market means New York time, 9:30 to 16:00 on weekdays (shorter on half days, shut "
    "on holidays). It applies to every instrument, including ones that trade all night."
)


def _case_lines(case: DraftCase, instrument: str) -> list[dict[str, Any]]:
    frame = case_timeframe(case)
    long = case.direction == "long"
    name = INSTRUMENT_NAMES[instrument]
    lines: list[dict[str, Any]] = []

    def amber_in(prefix: str, i: int) -> bool:
        return any(a.startswith(f"{prefix}.{i}.") for a in case.amber)

    for i, cond in enumerate(case.entry):
        lines.append(
            {
                "kind": "when",
                "text": ("When " if i == 0 else "and ") + condition_words(cond, frame),
                "amber": amber_in("entry", i),
                "value_ref": f"{case.id}.entry.{i}",
            }
        )
    verb = "buy" if long else "sell (go short on)"
    clamp = " (capped at 2% of your budget)" if case.risk_clamped else ""
    lines.append(
        {
            "kind": "then",
            "text": f"Then {verb} {name}, risking {_rupees(case.risk_paise)} at the stop{clamp}",
            "amber": "risk" in case.amber,
            "value_ref": f"{case.id}.risk",
        }
    )
    stop_amber = "stop" in case.amber
    stop_text = f"Stop {_pct(case.stop_pct)} {'below' if long else 'above'} entry"
    if stop_amber:
        stop_text += " (you didn't say; Fortitude suggests one day's typical move)"
    lines.append(
        {"kind": "stop", "text": stop_text, "amber": stop_amber, "value_ref": f"{case.id}.stop"}
    )
    if case.target_pct is not None:
        t_amber = "target" in case.amber
        text = f"Take profit {_pct(case.target_pct)} {'above' if long else 'below'} entry"
        if t_amber:
            text += " (you didn't say; twice the stop)"
        lines.append(
            {"kind": "target", "text": text, "amber": t_amber, "value_ref": f"{case.id}.target"}
        )
    if case.time_exit_days is not None:
        d = case.time_exit_days
        lines.append(
            {
                "kind": "time_exit",
                "text": f"Leave after {d} day{'s' if d != 1 else ''}",
                "amber": "time_exit" in case.amber,
                "value_ref": f"{case.id}.time_exit",
            }
        )
    if case.time_exit_hours is not None:
        h = case.time_exit_hours
        lines.append(
            {
                "kind": "time_exit",
                "text": f"Leave after {h} hour{'s' if h != 1 else ''}",
                "amber": "time_exit" in case.amber,
                "value_ref": f"{case.id}.time_exit",
            }
        )
    for i, cond in enumerate(case.signal_exit):
        lines.append(
            {
                "kind": "signal_exit",
                "text": ("Also leave when " if i == 0 else "and ") + condition_words(cond, frame),
                "amber": amber_in("signal_exit", i),
                "value_ref": f"{case.id}.signal_exit.{i}",
            }
        )
    return lines


def _card(case: DraftCase, instrument: str) -> dict[str, Any]:
    return {
        "case_id": case.id,
        "label": case.label,
        "lines": _case_lines(case, instrument),
        "unsupported_parts": [],
    }


def _unsupported(u: Unsupported, instrument: str | None) -> dict[str, Any]:
    message = "I can't do that yet. " + REASON_TEXT[u.reason]
    if u.detail:
        message += " " + u.detail
    nearest = _card(u.nearest, instrument or "GOLD") if u.nearest is not None else None
    return {
        "reason": u.reason.value,
        "message": message,
        "quote": u.quote,
        "needs_ack": u.needs_ack,
        "nearest_label": DIFFERENT if nearest else None,
        "nearest": nearest,
    }


def can_confirm(draft: Draft, *, acknowledged: bool = False) -> bool:
    """Confirm needs a case, no amber left, and any dropped part acknowledged."""
    if not draft.ready:
        return False
    return acknowledged or not any(u.needs_ack for u in draft.unsupported)


def compile_readback(draft: Draft, *, acknowledged: bool = False) -> dict[str, Any]:
    """The ``rule_readback.v1`` document for a draft."""
    inst = draft.instrument
    cases = [_card(c, inst) for c in draft.cases] if inst else []
    notes: list[str] = []
    if any(c["type"] == "rsi" for case in draft.cases for c in (*case.entry, *case.signal_exit)):
        notes.append(RSI_NOTE)
    if any(c.risk_clamped for c in draft.cases):
        notes.append(CLAMP_NOTE)
    footer: list[str] = []
    if inst:
        frame = FRAME_WORDS[draft_timeframe(draft)]
        footer.append(f"Decides on closed {frame} prices; trades fill at the next open.")
        if draft_timeframe(draft) != "1d" and any(
            c["type"] in {"ma", "rsi"}
            for case in draft.cases
            for c in (*case.entry, *case.signal_exit)
        ):
            footer.append(
                f"On {frame} prices an average or RSI counts bars of that size, not days."
            )
        if any(
            c["type"] == "us_session"
            for case in draft.cases
            for c in (*case.entry, *case.signal_exit)
        ):
            footer.append(SESSION_NOTE)
        if inst in US_SESSION_INSTRUMENTS:
            footer.append("Never opens a trade while the US market is shut.")
    footer += ["Not covered: " + REASON_TEXT[u.reason] for u in draft.unsupported if u.needs_ack]
    unsupported = [_unsupported(u, inst) for u in draft.unsupported]
    if not cases and not unsupported and not draft.question:
        notes.append(SUPPORTED_SUMMARY)
    return {
        "instrument": INSTRUMENT_NAMES.get(inst) if inst else None,
        "question": QUESTIONS.get(draft.question) if draft.question else None,
        "amber_count": draft.amber_total,
        "can_confirm": can_confirm(draft, acknowledged=acknowledged),
        "cases": cases,
        "unsupported": unsupported,
        "notes": notes,
        "footer": footer,
    }


def render_card_state(draft: Draft | None) -> str:
    """The current rules as plain lines for the next prompt, built by code alone.

    Case labels are model-written, so they are left out: the prompt gets numbers
    and words code produced, never anything the model said earlier (rule 3).
    """
    if draft is None or not draft.cases or draft.instrument is None:
        return "No rules yet."
    spec = to_spec(draft)
    out = [f"Instrument: {draft.instrument}"]
    frame = spec["timeframe"]
    for case, c in zip(draft.cases, spec["cases"], strict=True):
        parts = [
            f"{case.id}: {case.direction}",
            *[condition_words(x, frame) for x in c["entry"]["all_of"]],
        ]
        parts.append(f"stop {pct_text(case.stop_pct)}%")
        if case.target_pct is not None:
            parts.append(f"target {pct_text(case.target_pct)}%")
        if case.time_exit_days is not None:
            parts.append(f"leave after {case.time_exit_days} days")
        if case.time_exit_hours is not None:
            parts.append(f"leave after {case.time_exit_hours} hours")
        parts += ["also leave when " + condition_words(x, frame) for x in case.signal_exit]
        parts.append(f"risk {_rupees(case.risk_paise)}")
        out.append("; ".join(parts))
    return "\n".join(out)


def _spec_case(case: Mapping[str, Any], risk_paise: int) -> DraftCase:
    time_exit = case.get("time_exit") or {}
    target = case.get("target")
    return DraftCase(
        id=str(case["id"]),
        label=str(case["label"]),
        direction=str(case["direction"]),
        entry=tuple(case["entry"]["all_of"]),
        stop_pct=Decimal(str(case["stop"]["pct_from_entry"])),
        risk_paise=risk_paise,
        target_pct=Decimal(str(target["pct_from_entry"])) if target else None,
        time_exit_days=time_exit.get("after_days"),
        time_exit_hours=time_exit.get("after_hours"),
        signal_exit=tuple((case.get("signal_exit") or {}).get("all_of", ())),
    )


def saved_readback(spec: Mapping[str, Any], risk_per_case: Mapping[str, int]) -> dict[str, Any]:
    """A saved version read back as cards, for S21's "How I read it".

    Rendered by code from the stored ``rules_spec.v1`` and the risk he confirmed
    per case, through the same line writer as the live read-back, so the words he
    confirmed are the words he sees again. Nothing here is amber: every value was
    his, or confirmed by him, before it could be saved. Raises ``ValueError`` for
    a case with no stored risk - a saved rule always has one.
    """
    cases: list[DraftCase] = []
    for raw in spec["cases"]:
        risk = risk_per_case.get(str(raw["id"]))
        if risk is None:
            raise ValueError(f"no stored risk for case {raw['id']}")
        cases.append(_spec_case(raw, int(risk)))
    draft = Draft(name=str(spec["name"]), instrument=str(spec["instrument"]), cases=tuple(cases))
    full = compile_readback(draft)
    return {
        "instrument": full["instrument"],
        "timeframe": FRAME_WORDS[draft_timeframe(draft)],
        "cases": full["cases"],
        "notes": full["notes"],
        "footer": full["footer"],
    }
