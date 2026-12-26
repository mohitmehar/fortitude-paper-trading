"""How the api reaches a model without holding a key: the bridge, and the ports built on it.

The api holds no model key (CLAUDE.md, env-allowlist ``exclusive``). Its model
calls go through the agent process's loopback bridge
(``fortitude_core.net.model_bridge``), always *under* the gateway
(``fortitude_core.model_gateway.structured``): schema-validated, one retry, an
``Abstain`` rather than a guess, and D4's per-user Rs 50 a day read from and
added to his own ``ai_costs`` row.

This module builds the real ``RulesPort`` (Module 8's composer) on it. Ask Kisa
(``kisa``) and the research answer (``research_port``) use :class:`ApiModel` too.

With no ``MODEL_BRIDGE_TOKEN`` the api keeps the old behaviour: every model-backed
route answers 503 with a plain sentence.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime
from uuid import UUID

import structlog

from fortitude_api import copy
from fortitude_api.store import Store
from fortitude_core.model_gateway import CallRecord, ModelProvider, Tier
from fortitude_core.net.model_bridge import TIER_IDS, BridgeClient
from fortitude_core.timeutil import trading_day, utc_now
from fortitude_rules.composer import Composer, RulesConfig
from fortitude_rules.draft import Draft

__all__ = ["ApiModel", "BridgeRules", "record_calls"]

log = structlog.get_logger()


@dataclass(frozen=True, slots=True)
class ApiModel:
    """The api's handle on the model: a bridge client, or nothing."""

    client: BridgeClient | None = None

    @property
    def available(self) -> bool:
        return self.client is not None

    def provider(self, task: str) -> ModelProvider:
        if self.client is None:
            raise RuntimeError("the model bridge is not configured")
        return self.client.provider(task)

    @property
    def model_ids(self) -> dict[Tier, str]:
        return dict(TIER_IDS)


async def record_calls(
    store: Store, user_id: UUID, records: Sequence[CallRecord], day: date
) -> None:
    """Write each call to his ``ai_calls`` and add its cost to ``ai_costs``.

    Its own transaction, on purpose: the tokens were spent whether or not the
    request that asked for them then succeeds, and a cap that forgot a failed
    request could be walked past by anything that failed reliably.
    """
    if not records:
        return
    async with store.user(user_id) as tx:
        for record in records:
            await tx.record_ai_call(record, day)


class BridgeRules:
    """Module 8's composer, one fresh session per read, over the bridge.

    Each read is his typed words and nothing else (rule 3): no earlier model reply
    is kept between requests, so a read-back and the re-read at save time are the
    same call over the same words.
    """

    def __init__(
        self, store: Store, model: ApiModel, clock: Callable[[], datetime] = utc_now
    ) -> None:
        self._store = store
        self._model = model
        self._clock = clock

    async def read(self, user_id: UUID, text: str, instrument: str | None) -> Draft:
        from fortitude_api.context import ServiceError  # context imports this module's users

        if not self._model.available:
            raise ServiceError(503, copy.RULES_UNAVAILABLE, code="rules_unavailable")
        day = trading_day(self._clock())
        async with self._store.user(user_id) as tx:
            spent = await tx.ai_spent_paise(day)
            account = await tx.get_paper_account()
        config = RulesConfig(model_ids=self._model.model_ids)
        if account is not None and account.starting_paise > 0:
            config = replace(config, budget_paise=account.starting_paise)
        composer = Composer(
            user_id=str(user_id), provider=self._model.provider("rules_parse"), config=config
        )
        result = await composer.turn(text, spent_today_paise=spent)
        await record_calls(self._store, user_id, result.records, day)
        if result.draft is None:
            log.info(
                "rules.read_refused",
                abstain=result.abstain.reason.value if result.abstain else None,
                calls=len(result.records),
            )
            status = 503 if result.abstain is not None and not result.records else 422
            raise ServiceError(
                status, result.message or copy.RULES_UNAVAILABLE, code="rules_not_read"
            )
        draft = result.draft
        if draft.instrument is None and instrument is not None:
            # He picked the instrument on the screen; code sets it, the model did not.
            draft = replace(draft, instrument=instrument)
        return draft
