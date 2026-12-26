"""Every number this module uses, in one place (CLAUDE.md: Assumptions live in config).

``AgentConfig.from_env`` reads the environment variables the rest of the repo
already documents in ``.env.example`` (``ANTHROPIC_*``, ``AI_*``) and a handful
of ``AGENT_*`` ones for the thesis agent. Every default below is either a number
the spec states or is marked ``Assumption``.

Model ids are config, never code. ``ANTHROPIC_MODEL_SMALL`` defaults to a Haiku
model because that is the access the owner has said he has; if the large id is
left at its ``.env.example`` placeholder it falls back to the small one, so the
module comes alive with one key and one model.

The API key is held in a field that does not appear in ``repr``.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import time
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Final

__all__ = ["DEFAULT_MODEL_SMALL", "AgentConfig", "ConfigProblem"]

# Assumption: a Haiku id the owner can use. Override with ANTHROPIC_MODEL_SMALL.
DEFAULT_MODEL_SMALL: Final = "claude-haiku-4-5"

_PLACEHOLDER_PREFIX: Final = "set-current"


class ConfigProblem(ValueError):
    """A setting is unusable. Raised when the config is built, never later."""


def _text(env: Mapping[str, str], name: str, default: str = "") -> str:
    return env.get(name, default).strip()


def _int(env: Mapping[str, str], name: str, default: int, *, minimum: int = 0) -> int:
    raw = _text(env, name)
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError as error:
        raise ConfigProblem(f"{name} must be a whole number, got {raw!r}") from error
    if value < minimum:
        raise ConfigProblem(f"{name} must be at least {minimum}, got {value}")
    return value


def _dec(env: Mapping[str, str], name: str, default: str) -> Decimal:
    raw = _text(env, name) or default
    try:
        value = Decimal(raw)
    except InvalidOperation as error:
        raise ConfigProblem(f"{name} must be a decimal, got {raw!r}") from error
    if not value.is_finite() or value < 0:
        raise ConfigProblem(f"{name} must be a finite number of zero or more, got {raw!r}")
    return value


def _model(env: Mapping[str, str], name: str, fallback: str) -> str:
    raw = _text(env, name)
    if not raw or raw.startswith(_PLACEHOLDER_PREFIX):
        return fallback
    return raw


def _clock(env: Mapping[str, str], name: str, default: time) -> time:
    raw = _text(env, name)
    if not raw:
        return default
    try:
        hour, minute = raw.split(":")
        return time(int(hour), int(minute))
    except ValueError as error:
        raise ConfigProblem(f"{name} must look like 23:00, got {raw!r}") from error


def _environment() -> Mapping[str, str]:
    """`.env` merged under the real environment, cached for the process.

    The repo root is three parents up from this file. A missing `.env` is
    normal - in CI there is none, and the environment carries everything.
    """
    global _ENV_CACHE
    if _ENV_CACHE is None:
        from fortitude_core.config import read_dotenv

        root = Path(__file__).resolve().parents[3]
        _ENV_CACHE = {**read_dotenv(root / ".env"), **os.environ}
    return _ENV_CACHE


_ENV_CACHE: Mapping[str, str] | None = None


@dataclass(frozen=True, slots=True)
class AgentConfig:
    # ---- model gateway --------------------------------------------------
    anthropic_api_key: str = field(default="", repr=False)
    model_large: str = DEFAULT_MODEL_SMALL
    model_small: str = DEFAULT_MODEL_SMALL
    api_url: str = "https://api.anthropic.com/v1/messages"
    api_version: str = "2023-06-01"
    timeout_seconds: int = 30
    max_retries: int = 1
    max_output_tokens: int = 1200
    max_tool_rounds: int = 2

    # ---- cost (D4) ------------------------------------------------------
    daily_cap_paise: int = 5000  # Rs 50 per user per day
    agent_reserve_paise: int = 2500  # Rs 25 of it is the agent's
    weekly_target_paise: int = 10000  # Rs 100 per active trader per week
    fx_paise_per_usd: int = 8800  # Assumption, for cost accounting only
    # USD per million tokens, from the published price list on 14 Nov 2026 -
    # no longer an Assumption. Both tiers were priced at 1/5, which was wrong in
    # both directions: it overstated the small tier TENFOLD and understated the
    # large one by half. An error here moves the cap rather than a safety rule,
    # so it fails quietly: the agent would have paused itself long before it had
    # spent anything like D4's limit, and nobody would have known why.
    # Large tier is Sonnet 5.6 (same rates as 5.5), small is Haiku 5.5. Haiku's rate rises to
    # 0.50/2.50 above a 100K-token prompt, which the agent never sends.
    large_input_usd_per_mtok: Decimal = Decimal("2")
    large_output_usd_per_mtok: Decimal = Decimal("10")
    small_input_usd_per_mtok: Decimal = Decimal("0.10")
    small_output_usd_per_mtok: Decimal = Decimal("0.50")
    cache_read_discount: Decimal = Decimal("0.1")
    # Worst case one call can cost, used to stop a call that would cross the cap.
    # Assumption: the spec's agent prompt is about Rs 4.3, so Rs 6 is generous.
    call_estimate_large_paise: int = 600
    call_estimate_small_paise: int = 30

    # ---- schedule (A3) --------------------------------------------------
    slot_hours: tuple[int, ...] = (24, 2)  # Assumption (PRD)
    recheck_minutes: int = 15
    # The driver (driver.py). Assumptions: how often it looks, how late a slot may
    # still run (a missed card is moot), and how long one pass may take before it
    # counts as hung.
    tick_seconds: int = 30
    slot_lateness_minutes: int = 30
    tick_timeout_seconds: int = 300
    quiet_start: time = time(23, 0)
    quiet_end: time = time(7, 0)

    # ---- triggers (A3) -- Assumptions, tune on the paper run ------------
    max_trigger_calls_per_day: int = 6
    instrument_gap_minutes: int = 60
    large_move_multiple: Decimal = Decimal("0.5")  # of the typical one-day move, in 15 min
    stress_fraction: Decimal = Decimal("0.5")  # of the stop distance already lost
    near_invalidation_fraction: Decimal = Decimal("0.1")
    stale_price_seconds: int = 30  # CLAUDE.md rule 11

    # ---- proposals (A3) -------------------------------------------------
    ttl_minutes_t24: int = 60
    ttl_minutes_t2: int = 10
    reprice_fraction: Decimal = Decimal("0.5")  # of the stop distance
    min_stop_pct: Decimal = Decimal("0.002")  # Assumption: stop 0.2% to 10% of price
    max_stop_pct: Decimal = Decimal("0.10")
    liq_stop_multiple: Decimal = Decimal("3")  # K1: forced close at least 3x the stop
    max_leverage_ceiling: Decimal = Decimal("5")  # CLAUDE.md rule 2

    # ---- event card (A3) ------------------------------------------------
    similar_events: int = 8
    similar_events_min: int = 4
    own_trades_min: int = 3
    own_trade_window_minutes: int = 30
    move_window_minutes: int = 240  # Assumption: how long after an event a move is measured

    # ---- mandate and autonomy (A2, A4) ----------------------------------
    mandate_days: int = 14
    renew_notice_days: int = 2
    restart_after_total_loss_hours: int = 24
    unlock_trades: int = 5
    unlock_days: int = 7

    # ---- scorecard (A6) -------------------------------------------------
    scorecard_min_trades: int = 30

    # ---- wallet figures (A7) --------------------------------------------
    wallet_stale_minutes: int = 60

    # ---- instruments that need the US market open for a new entry --------
    us_gated_instruments: tuple[str, ...] = (
        "QQQX",
        "SPYX",
        "NVDAX",
        "TSLAX",
        "AAPLX",
        "SLVONUSD",
        "OILUSD",
    )

    # -----------------------------------------------------------------
    @property
    def gateway_ready(self) -> bool:
        """Can this process make a model call at all? No key, no calls."""
        return bool(self.anthropic_api_key)

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> AgentConfig:
        # `.env` under the real environment, which is what every other service
        # in this repo does. docs/OWNER-SETUP.md tells the owner to put
        # ANTHROPIC_API_KEY there; reading os.environ alone meant a key placed
        # exactly where the documentation says reported "not set", and the
        # service idled - correctly, and unhelpfully. An explicit `env` still
        # wins outright, so the tests that pass a dict are untouched.
        e = _environment() if env is None else env
        small = _model(e, "ANTHROPIC_MODEL_SMALL", DEFAULT_MODEL_SMALL)
        large = _model(e, "ANTHROPIC_MODEL_LARGE", small)
        cap = _int(e, "AI_DAILY_COST_CAP_PAISE", 5000, minimum=1)
        reserve = _int(e, "AGENT_DAILY_RESERVE_PAISE", 2500)
        if reserve > cap:
            raise ConfigProblem(
                f"AGENT_DAILY_RESERVE_PAISE ({reserve}) cannot exceed the cap ({cap})"
            )
        ceiling = _dec(e, "AGENT_MAX_LEVERAGE_CEILING", "5")
        if ceiling > Decimal("5") or ceiling <= 0:
            raise ConfigProblem("AGENT_MAX_LEVERAGE_CEILING can be tightened below 5, never above")
        multiple = _dec(e, "AGENT_LIQ_STOP_MULTIPLE", "3")
        if multiple < Decimal("3"):
            raise ConfigProblem("AGENT_LIQ_STOP_MULTIPLE cannot go below 3 (K1)")
        return cls(
            anthropic_api_key=_text(e, "ANTHROPIC_API_KEY"),
            model_large=large,
            model_small=small,
            api_url=_text(e, "ANTHROPIC_API_URL", "https://api.anthropic.com/v1/messages"),
            timeout_seconds=_int(e, "AI_TIMEOUT_SECONDS", 30, minimum=1),
            max_retries=_int(e, "AI_MAX_RETRIES", 1),
            daily_cap_paise=cap,
            agent_reserve_paise=reserve,
            weekly_target_paise=_int(e, "AI_WEEKLY_TARGET_PAISE", 10000, minimum=1),
            fx_paise_per_usd=_int(e, "AI_COST_FX_PAISE_PER_USD", 8800, minimum=1),
            large_input_usd_per_mtok=_dec(e, "AI_LARGE_INPUT_USD_PER_MTOK", "2"),
            large_output_usd_per_mtok=_dec(e, "AI_LARGE_OUTPUT_USD_PER_MTOK", "10"),
            small_input_usd_per_mtok=_dec(e, "AI_SMALL_INPUT_USD_PER_MTOK", "0.10"),
            small_output_usd_per_mtok=_dec(e, "AI_SMALL_OUTPUT_USD_PER_MTOK", "0.50"),
            tick_seconds=_int(e, "AGENT_TICK_SECONDS", 30, minimum=1),
            slot_lateness_minutes=_int(e, "AGENT_SLOT_LATENESS_MINUTES", 30, minimum=1),
            tick_timeout_seconds=_int(e, "AGENT_TICK_TIMEOUT_SECONDS", 300, minimum=1),
            max_trigger_calls_per_day=_int(e, "AGENT_MAX_TRIGGER_CALLS_PER_DAY", 6, minimum=1),
            instrument_gap_minutes=_int(e, "AGENT_INSTRUMENT_GAP_MINUTES", 60),
            large_move_multiple=_dec(e, "AGENT_LARGE_MOVE_MULTIPLE", "0.5"),
            stress_fraction=_dec(e, "AGENT_STRESS_FRACTION", "0.5"),
            near_invalidation_fraction=_dec(e, "AGENT_NEAR_INVALIDATION_FRACTION", "0.1"),
            ttl_minutes_t24=_int(e, "AGENT_TTL_MINUTES_T24", 60, minimum=1),
            ttl_minutes_t2=_int(e, "AGENT_TTL_MINUTES_T2", 10, minimum=1),
            max_leverage_ceiling=ceiling,
            liq_stop_multiple=multiple,
            similar_events=_int(e, "AGENT_SIMILAR_EVENTS", 8, minimum=1),
            similar_events_min=_int(e, "AGENT_SIMILAR_EVENTS_MIN", 4, minimum=1),
            own_trades_min=_int(e, "AGENT_OWN_TRADES_MIN", 3, minimum=1),
            mandate_days=_int(e, "AGENT_MANDATE_DAYS", 14, minimum=1),
            unlock_trades=_int(e, "AGENT_UNLOCK_TRADES", 5, minimum=1),
            unlock_days=_int(e, "AGENT_UNLOCK_DAYS", 7, minimum=1),
            quiet_start=_clock(e, "AGENT_QUIET_START", time(23, 0)),
            quiet_end=_clock(e, "AGENT_QUIET_END", time(7, 0)),
        )
