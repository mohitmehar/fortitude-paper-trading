"""``POST /v1/kisa/ask``: screen, gather facts, compose, check, record the spend.

:func:`answer_question` is the whole pipeline over a ready fact pack and a model
provider, with no database: the ``kisa_chat`` eval suite drives exactly it.
:func:`ask_kisa` adds what the route needs around it - his rate limit, D4's
Rs 50 a day read from ``ai_costs``, the tools over his own account, and the
``ai_calls``/``ai_costs`` rows the call cost.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from datetime import datetime, timedelta
from typing import Any, Final

import jsonschema
import structlog

from fortitude_api.kisa.compose import (
    LINK_LABELS,
    answer_schema,
    cited_facts,
    compose_answer,
)
from fortitude_api.kisa.followup import resolve_follow_up
from fortitude_api.kisa.hinglish import in_english
from fortitude_api.kisa.overview import BIGGEST_FALL, BIGGEST_RISE, HEADLINES, NEXT_EVENT, REOPEN
from fortitude_api.kisa.screen import FIXED_LINKS, screen_question
from fortitude_api.kisa.tools import (
    WHICH_MARKET,
    Fact,
    FactPack,
    KisaEnv,
    PlainReading,
    TradingReads,
    aliases_for,
    code_reply,
    gather,
    instruments_named,
    move_question_symbol,
    plain_reading,
    unread,
)
from fortitude_api.kisa.topic import Topic, plan_for, read_topic
from fortitude_api.kisa.whatif import parse_what_if
from fortitude_core.model_gateway import DAILY_CAP_PAISE, CallRecord, ModelProvider, Tier
from fortitude_core.timeutil import trading_day, trading_day_bounds

__all__ = ["CAPPED_TEXT", "NOTE", "OFF_TEXT", "answer_question", "ask_kisa"]

log = structlog.get_logger()

NOTE: Final = "Kisa reads only. She can't place, change or close a trade."
OFF_TEXT: Final = "Kisa can't answer right now. Try again shortly."
CAPPED_TEXT: Final = "I've used today's allowance for questions. I'll be back after 05:30 IST."
CANNOT_TEXT: Final = (
    "I can't answer that from what I can see. I can tell you about your positions, "
    "orders, limits, an instrument's price or indicators, all the markets at once, recent "
    "headlines or a term."
)
NO_REASON_TEXT: Final = (
    "I have no headline or scheduled event to put beside that move, so I can't say what was "
    "behind it."
)
INVALID_TEXT: Final = (
    "I couldn't put a reliable answer together for that. Try asking it another way."
)

#: An honest "I can't see that" still says where he can look himself.
_CANNOT_LINKS: Final = ["/positions", "/news", "/limits"]

#: The facts for a topic, and the reading code can word alone. None: no market was named.
TopicFacts = Callable[[Topic], Awaitable[tuple[FactPack, PlainReading | None] | None]]

_DECLINE_LINKS: Final = {
    "tip_request": ["/news", "/trade/ticket"],
    "action_request": ["/trade/ticket", "/positions"],
}


def _link(href: str) -> dict[str, str]:
    label = LINK_LABELS.get(href)
    if label is None:
        if href.startswith("/orders/"):
            label = "Why this order"
        elif href.startswith("/news/"):
            label = "Headlines"
        elif href.startswith("/trade/chart/"):
            label = "Chart"
        else:
            label = "Open"
    return {"href": href, "label": label}


def _doc(
    status: str,
    reason: str,
    sentences: list[dict[str, Any]],
    *,
    facts: list[dict[str, Any]] | None = None,
    links: list[str] | None = None,
    tools: list[str] | None = None,
    now: datetime,
) -> dict[str, Any]:
    hrefs = list(dict.fromkeys(links or []))[:4]
    doc = {
        "status": status,
        "reason": reason,
        "sentences": sentences,
        "facts": facts or [],
        "links": [_link(h) for h in hrefs],
        "tools_used": tools or [],
        "note": NOTE,
        "asked_at": now.isoformat(),
    }
    jsonschema.validate(doc, answer_schema())  # an answer that fails its schema is not shown
    return doc


def _say(text: str) -> list[dict[str, Any]]:
    return [{"text": text, "facts": []}]


async def answer_question(
    question: str,
    facts: Callable[[], Awaitable[FactPack]],
    *,
    provider: ModelProvider | None,
    model_ids: Mapping[Tier, str],
    spent_today_paise: int,
    now: datetime,
    cap_paise: int = DAILY_CAP_PAISE,
    trace: dict[str, str] | None = None,
    around_move: Callable[[], Awaitable[Mapping[str, Any] | None]] | None = None,
    asked: str | None = None,
    plain: PlainReading | None = None,
    fixed: tuple[str, str] | None = None,
    by_topic: TopicFacts | None = None,
    topic_provider: ModelProvider | None = None,
) -> tuple[dict[str, Any], list[CallRecord]]:
    """The answer document and the calls it cost. Never raises for a model failure.

    ``trace`` gets a ``detail`` finer than the wire's ``reason``, for the metrics
    event only: who declined (the screen or the model), why Kisa abstained (no
    facts were gathered, or the model could not answer from them), and which
    fixed reply was given. Never the question and never the model's output.

    ``fixed`` is a sentence code already has ("Which market?"). ``by_topic`` is
    given only when code could not tell what the question is about: one call
    picks a topic from a fixed list, and it returns the facts for that topic.
    """
    detail = trace if trace is not None else {}
    # ``asked`` is what he typed when ``question`` is it joined to his previous
    # question (a follow-up): his own words alone decide a greeting or distress.
    alone = screen_question(asked) if asked is not None and asked != question else None
    screen = alone if alone is not None and alone.kind != "ok" else screen_question(question)
    detail["detail"] = f"screen_{screen.kind}"
    if screen.kind in ("tip_request", "action_request"):
        return (
            _doc(
                "declined",
                screen.kind,
                _say(screen.text),
                links=_DECLINE_LINKS[screen.kind],
                now=now,
            ),
            [],
        )
    if screen.kind in FIXED_LINKS:
        # Code's own words, with no model call: a greeting, "what can you do", or
        # a trader who says he is losing badly (pointed at Limits and STOP).
        return (
            _doc("answered", "", _say(screen.text), links=FIXED_LINKS[screen.kind], now=now),
            [],
        )
    if screen.kind != "ok":
        return _doc("declined", screen.kind, _say(screen.text), now=now), []
    if fixed is not None:
        detail["detail"], sentence = fixed
        return _doc("answered", "", _say(sentence), now=now), []
    pack: FactPack | None = None
    if plain is not None:
        # "Gold RSI": every word he asked for is a figure code has, so code says it.
        # No model call, so it costs nothing and works when the model does not.
        pack = await facts()
        reading = _reading_doc(pack, plain, now)
        if reading is not None:
            detail["detail"] = "code_reading"
            return reading, []
    if provider is None:
        detail["detail"] = "model_unavailable"
        return _doc("abstained", "model_unavailable", _say(OFF_TEXT), now=now), []
    if spent_today_paise >= cap_paise:
        detail["detail"] = "cost_cap"
        # D4's cap is a hard stop here. The gateway would drop an explanation to the
        # small model past the cap; Kisa already runs there, so there is nothing cheaper.
        return _doc("abstained", "cost_cap", _say(CAPPED_TEXT), now=now), []

    read: list[CallRecord] = []
    if by_topic is not None:
        topic, read = await read_topic(
            question,
            provider=topic_provider or provider,
            model_ids=model_ids,
            spent_today_paise=spent_today_paise,
        )
        spent_today_paise += sum(r.cost_paise for r in read)
        if topic is not None:
            detail["detail"] = f"topic_{topic.topic}"
            told = _topic_reply(topic, now)
            if told is not None:
                return told, read
            chosen = await by_topic(topic)
            if chosen is None:
                return _doc("answered", "", _say(WHICH_MARKET), now=now), read
            pack, plain = chosen
            reading = None if plain is None else _reading_doc(pack, plain, now)
            if reading is not None:
                return reading, read
    if pack is None:
        pack = await facts()
    if not pack.facts:
        detail["detail"] = "no_facts_gathered"
        return _doc("abstained", "no_facts", _say(CANNOT_TEXT), links=_CANNOT_LINKS, now=now), read
    if around_move is not None:
        joined = await _with_research(pack, around_move, now)
        if joined is not None:
            detail["detail"] = "research_answer"
            return joined, read
    composed = await compose_answer(
        question,
        pack,
        provider=provider,
        model_ids=model_ids,
        spent_today_paise=spent_today_paise,
    )
    composed.records[:0] = read
    checked = composed.checked
    tools = pack.tools_used
    if checked is None:
        reason = "cost_cap" if composed.abstain_reason == "cost_cap" else "invalid_reply"
        if composed.abstain_reason in ("timeout", "provider_error"):
            reason = "model_unavailable"
        text = {"cost_cap": CAPPED_TEXT, "model_unavailable": OFF_TEXT}.get(reason, INVALID_TEXT)
        detail["detail"] = reason
        doc = _doc("abstained", reason, _say(text), links=_CANNOT_LINKS, tools=tools, now=now)
        return doc, composed.records
    detail["detail"] = {
        "decline_advice": "model_decline_advice",
        "decline_action": "model_decline_action",
        "cannot_answer": "model_cannot_answer",
    }.get(checked.verdict, "answered")
    if checked.verdict == "decline_advice":
        doc = _doc(
            "declined",
            "tip_request",
            _say(screen_text("tip_request")),
            links=_DECLINE_LINKS["tip_request"],
            tools=tools,
            now=now,
        )
        return doc, composed.records
    if checked.verdict == "decline_action":
        doc = _doc(
            "declined",
            "action_request",
            _say(screen_text("action_request")),
            links=_DECLINE_LINKS["action_request"],
            tools=tools,
            now=now,
        )
        return doc, composed.records
    if checked.verdict == "cannot_answer":
        return _doc(
            "abstained", "no_facts", _say(CANNOT_TEXT), links=_CANNOT_LINKS, tools=tools, now=now
        ), composed.records

    cited = cited_facts(checked.sentences, pack)
    links = [*checked.links, *[f.href for f in cited if f.href]]
    doc = _doc(
        "answered",
        "",
        checked.sentences,
        facts=[f.to_json() for f in cited],
        links=[h for h in links if h],
        tools=tools,
        now=now,
    )
    return doc, composed.records


def _topic_reply(topic: Topic, now: datetime) -> dict[str, Any] | None:
    """The fixed wording for a topic that needs no facts: a tip, an action, or none of them."""
    for name, kind in (("advice", "tip_request"), ("action", "action_request")):
        if topic.topic == name:
            return _doc(
                "declined", kind, _say(screen_text(kind)), links=_DECLINE_LINKS[kind], now=now
            )
    if topic.topic == "other":
        return _doc("abstained", "no_facts", _say(CANNOT_TEXT), links=_CANNOT_LINKS, now=now)
    return None


def _is_moves_own_sentence(sentence: Mapping[str, Any], research: Mapping[str, Any]) -> bool:
    """D6's move fact: always its first, from our own prices (``build_fact_pack``)."""
    if list(sentence.get("fact_ids", [])) != ["F1"]:
        return False
    cited = sentence.get("citations", [])
    return any(
        c["n"] in cited and c.get("source") == "Our prices" for c in research.get("citations", [])
    )


def _reading_doc(pack: FactPack, plain: PlainReading, now: datetime) -> dict[str, Any] | None:
    """The facts he asked for, one sentence each, or None when no read returned one."""
    wanted = [f for f in pack.facts if plain.wants(f)]
    if not wanted:
        return None
    if plain.what_if:
        # Each fact is a whole sentence already.
        return _doc(
            "answered",
            "",
            [{"text": f.value, "facts": [f.id]} for f in wanted[:4]],
            facts=[f.to_json() for f in wanted],
            links=[f.href for f in wanted if f.href],
            tools=pack.tools_used,
            now=now,
        )
    if plain.overview:
        return _overview_doc(pack, wanted, plain.movers, now)
    said = [_reading_sentence(f.tool, f.label, f.value) for f in wanted]
    # The answer holds four sentences: with more readings, neighbours share one.
    per = -(-len(said) // 4)
    sentences = [
        {
            "text": " ".join(said[i : i + per]),
            "facts": [f.id for f in wanted[i : i + per]],
        }
        for i in range(0, len(said), per)
    ]
    return _doc(
        "answered",
        "",
        sentences,
        facts=[f.to_json() for f in wanted],
        links=[f.href for f in wanted if f.href],
        tools=pack.tools_used,
        now=now,
    )


#: The metals and oil go in one block, the indices and shares in the next.
_COMMODITIES: Final = ("/trade/chart/XAU", "/trade/chart/SLV", "/trade/chart/OIL")


def _overview_doc(
    pack: FactPack, wanted: list[Fact], movers: bool, now: datetime
) -> dict[str, Any]:
    """Every market on its own line, then the biggest moves, then what is next."""
    closing = {BIGGEST_RISE, BIGGEST_FALL, REOPEN, NEXT_EVENT, HEADLINES}
    markets = [f for f in wanted if f.label not in closing]
    commodities = [f for f in markets if (f.href or "").startswith(_COMMODITIES)]
    biggest = [f for f in wanted if f.label in (BIGGEST_RISE, BIGGEST_FALL)]
    after = [f for f in wanted if f.label in (REOPEN, NEXT_EVENT, HEADLINES)]
    lists = [commodities, [f for f in markets if f not in commodities]]
    blocks = [biggest, *lists, after] if movers else [*lists, biggest, after]
    return _doc(
        "answered",
        "",
        [
            {
                "text": "\n".join(f"{f.label}: {f.value}." for f in block),
                "facts": [f.id for f in block],
            }
            for block in blocks
            if block
        ],
        facts=[f.to_json() for f in wanted],
        links=["/news"],
        tools=pack.tools_used,
        now=now,
    )


def _reading_sentence(tool: str, label: str, value: str) -> str:
    if tool == "indicators":
        # The label ends with its candles, which the value says too.
        subject = label.rsplit(", ", 1)[0]
        return (
            f"{subject}{' are ' if 'Bands' in subject or 'readings' in subject else ' is '}{value}."
        )
    if label.endswith(" mark price"):
        name = label.removesuffix(" mark price")
        return (
            f"There is no {name} price right now." if value == "none" else f"{name} is at {value}."
        )
    return f"{label}: {value}."


async def _with_research(
    pack: FactPack,
    around_move: Callable[[], Awaitable[Mapping[str, Any] | None]],
    now: datetime,
) -> dict[str, Any] | None:
    """ "Why did gold move?": code's own move figure, then D6's sourced sentences.

    D6 (the news screen's "what happened around the move") is the one path
    allowed to say what was on record around a move: the model only orders
    fact ids there and code writes every sentence, with its own screens and a
    second check. Kisa adds the move itself from her ``market_move`` fact and
    writes nothing else, so no model call of hers is made and no headline is
    restated in her words. If D6 declines or abstains, Kisa answers as usual.

    D6 opens with a move figure of its own. Beside Kisa's, two slightly different
    numbers for one question read as a mistake (seen live, 25 Dec 2026), so hers
    stands and D6's is left out; ``ask_kisa`` gives D6 the same trading day.
    """
    try:
        research = await around_move()
    except Exception as error:
        log.warning("kisa.research_failed", error_type=type(error).__name__)
        return None
    if not research or research.get("status") != "answered" or not research.get("sentences"):
        return None
    move = next(
        (f for f in pack.facts if f.tool == "market_move" and " move since " in f.label), None
    )
    sentences: list[dict[str, Any]] = []
    facts: list[dict[str, Any]] = []
    if move is not None:
        sentences.append({"text": f"{move.label}: {move.value}.", "facts": [move.id]})
        facts.append(move.to_json())
    symbol = str(research.get("instrument") or "")
    said = list(research["sentences"])
    if move is not None and _is_moves_own_sentence(said[0], research):
        said = said[1:]
        if not said:
            sentences.append({"text": NO_REASON_TEXT, "facts": []})
    used = {n for s in said for n in s.get("citations", [])}
    for c in research.get("citations", []):
        if c["n"] not in used:
            continue
        facts.append(
            {
                "id": f"r{c['n']}",
                "tool": "research",
                "label": f"Source {c['n']}: {c.get('source', '')}",
                "value": str(c.get("stamp", "")),
                "href": f"/news/{symbol}" if symbol else "/news",
            }
        )
    for s in said[: 4 - len(sentences)]:
        sentences.append(
            {"text": str(s["text"]), "facts": [f"r{n}" for n in s.get("citations", [])]}
        )
    links = [f"/news/{symbol}" if symbol else "/news"]
    if move is not None and move.href:
        links.append(move.href)
    return _doc(
        "answered",
        "",
        sentences,
        facts=facts,
        links=links,
        tools=[*pack.tools_used, "research"],
        now=now,
    )


def screen_text(kind: str) -> str:
    from fortitude_api.kisa.screen import ACTION_TEXT, TIP_TEXT

    return TIP_TEXT if kind == "tip_request" else ACTION_TEXT


async def ask_kisa(
    ctx: Any, tx: Any, question: str, previous_question: str | None = None
) -> dict[str, Any]:
    """The route's work. ``ctx``/``tx`` are the api's ``Ctx`` and ``UserTx``.

    ``previous_question`` is his own last question, sent by the browser so a
    follow-up ("and silver?") can be read (:mod:`fortitude_api.kisa.followup`).
    It is never Kisa's answer, and it is not stored.
    """
    from fortitude_api import curated_calendar
    from fortitude_api import limits as limits_service
    from fortitude_api import why as why_service
    from fortitude_api.context import ServiceError
    from fortitude_api.model_port import record_calls

    wait = ctx.limiters.kisa.take(str(tx.user_id))
    if wait:
        raise ServiceError(
            429,
            "That's a lot of questions this hour. Try again a little later.",
            code="rate_limited",
            retry_after=wait,
        )
    now = ctx.now()
    day = trading_day(now)
    spent = await tx.ai_spent_paise(day)

    async def read_limits() -> Mapping[str, Any] | None:
        try:
            body: Mapping[str, Any] = await limits_service.get_limits(ctx, tx)
        except ServiceError:
            return None
        return body

    async def read_headlines(symbols: list[str] | None) -> Mapping[str, Any] | None:
        try:
            body: Mapping[str, Any] = await ctx.news.news(symbols, now)
        except ServiceError:
            return None
        return body

    async def read_calendar(symbol: str | None) -> Mapping[str, Any] | None:
        # The next seven days of the curated calendar, and the US session now.
        try:
            body: Mapping[str, Any] = await curated_calendar.read_calendar(
                tx, now, start=now, end=now + timedelta(days=7), instrument=symbol
            )
        except ServiceError:
            return None
        return body

    async def read_closed(since: datetime | None) -> list[Any]:
        return list(await tx.closed_trades(since, None, 5000))

    async def read_order_why(order_ref: str) -> Mapping[str, Any] | None:
        # The why page's own pure builder over his own order's record. Not
        # ``open_why``: that records a page view, and he opened no page.
        doc = await tx.order_trace(order_ref)
        if doc is None:
            return None
        trace: Mapping[str, Any] = why_service.build_trace(doc)
        return trace

    env = KisaEnv(
        tx.user_id,
        TradingReads(ctx.trading),
        now,
        read_limits,
        read_headlines,
        calendar=read_calendar,
        closed=read_closed,
        order_why=read_order_why,
    )

    asked = question
    try:
        symbols = [r.symbol for r in await TradingReads(ctx.trading).instruments(tx.user_id)]
    except Exception:
        symbols = []
    if parse_what_if(in_english(asked)) and not instruments_named(in_english(asked), symbols):
        # "What if it falls 2%" after "gold price": the market he was asking about.
        before = instruments_named(in_english(previous_question or ""), symbols)
        if len(before) == 1:
            question = f"{asked} ({aliases_for(before[0])[0]})"
    # "Gold RSI" is short enough to look like a follow-up, and stands on its own.
    # Code reads his words with the Hindi ones swapped (``in_english``); the model is
    # only ever given his own.
    plain = plain_reading(in_english(question), symbols)
    # A market the app does not have is not a follow-up about the one he asked of before.
    fixed = None if plain is not None else code_reply(in_english(asked), symbols)
    if plain is None and (fixed is None or fixed[0] == "which_market"):
        question = resolve_follow_up(
            asked, previous_question, symbols, instruments_named, aliases_for
        )
        joined = in_english(question)
        plain = plain_reading(joined, symbols)
        if plain is not None or instruments_named(joined, symbols):
            fixed = None
        else:
            fixed = fixed or code_reply(joined, symbols)
    read = in_english(question)

    async def facts() -> FactPack:
        return await gather(env, read)

    async def by_topic(topic: Topic) -> tuple[FactPack, PlainReading | None] | None:
        chosen = plan_for(topic, symbols)
        if chosen is None:
            return None
        plan, reading = chosen
        return await gather(env, read, plan), reading

    around_move = None
    move_symbol = move_question_symbol(read, symbols)
    if move_symbol is not None:
        from fortitude_api.research_port import ask_research

        async def around_move() -> Mapping[str, Any] | None:
            try:
                return await ask_research(
                    ctx, tx, move_symbol, question, since=trading_day_bounds(now)[0]
                )
            except ServiceError:
                return None

    provider = ctx.model.provider("kisa_answer") if ctx.model.available else None
    to_read = bool(symbols) and unread(read, symbols)
    trace: dict[str, str] = {}
    doc, records = await answer_question(
        question,
        facts,
        provider=provider,
        model_ids=ctx.model.model_ids,
        spent_today_paise=spent,
        now=now,
        trace=trace,
        around_move=around_move,
        asked=asked,
        plain=plain,
        fixed=fixed,
        by_topic=by_topic if to_read else None,
        topic_provider=ctx.model.provider("kisa_topic")
        if to_read and ctx.model.available
        else None,
    )
    await record_calls(ctx.store, tx.user_id, records, day)
    await tx.emit(
        "kisa.question_answered",
        props={
            "status": doc["status"],
            "reason": doc["reason"],
            "detail": trace.get("detail", ""),
            "follow_up": question != asked,
            "tools": doc["tools_used"],
            "facts_cited": len(doc["facts"]),
            "calls": len(records),
            "cost_paise": sum(r.cost_paise for r in records),
        },
    )
    log.info(
        "kisa.answered",
        status=doc["status"],
        reason=doc["reason"],
        detail=trace.get("detail", ""),
        calls=len(records),
    )
    return doc
